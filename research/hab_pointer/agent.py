"""PointerHABAgent: the Pointer arm (feasibility gate + milestone planner on Claude, open-model executor) as a
HealthAdminBench agent. Select with
    --agent-module hab_pointer.agent --agent pointer --model Qwen3.8-27B --agent-setting base_url=http://127.0.0.1:8000/v1

Like HAB's own computer-use agents (anthropic_cua_agent.py), the whole episode runs inside the first get_action()
call, acting on the Playwright page directly, and then returns done(); HAB then evaluates the final portal state.
One harness step = one executor predict() as on OSWorld: a GUI action, or a WAIT when the executor's inner budget
of LLM turns runs out. The step cap is HAB's per-task limit (EpisodeContext.step_limit: per difficulty, doubled for
screenshot_only), plus a wall-time limit.

Changes from the OSWorld arm (pointer_harness), all forced by HAB having one browser tab and no VM:
- Tools: GUI tools act on the page (page.py); chrome_cdp / probe_chrome_cdp evaluate JavaScript in the page; the shell,
  file, package, window and app tools are not offered. The upstream prompts are kept and an environment note is
  appended to each role's system prompt; the executor's coordinate edits (0-999) are kept.
- No KnowledgeBank: its preseeded facts describe the OSWorld Ubuntu VM.
- prompt mode "general": the HAB portal guidance the CUA agents get (get_hints_for_task, coordinate) is appended to
  the task instruction that the gate, planner and executor see.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from agents.ui_mate_agent import process_image
from pointer import tools as ptools
from pointer.prompts import FEASIBILITY_GATE_SYSTEM_PROMPT
from pointer.types import AgentState, ExecutorAction, ExecutorDecision, Phase
from pointer.utils import ToolResult, resize_and_encode_png
from pointer_harness import executor as pexec
from pointer_harness.plan_view import view_note
from pointer_harness.claude_agents import CLAUDE_MODEL, CLAUDE_SPACE, GATE_TOOLS, ClaudeToolLoop, FeasibilityGate, Planner

from harness.agents.base import BaseAgent
from harness.agents.registry import AgentSpec
from harness.healthcare_hints import get_hints_for_task
from harness.prompts import ActionSpace, ObservationMode, PromptMode

from harness.benchmark_clock import BENCHMARK_DATE_PROMPT_TEXT

from .closure import HABClosurePlanner
from .page import PAGE_GUI_TOOLS, VIEWPORT, PageHandle, scaler

logger = logging.getLogger("hab_pointer")

ENV_NOTE = """

## Environment for this run (overrides any Ubuntu VM / desktop description above)

The screen is a single Chromium browser tab (1280x720 viewport) showing web portals for healthcare
administration: an EHR, payer portals and a fax portal. There is no desktop, terminal, file system, address bar,
window manager or other application, and no shell, Python, file, package, window or application tools: only the
tools listed for you exist. Move between pages and portals with the links and buttons inside the pages.
Documents are handled inside the portals: downloading a document in the EHR makes it available to attach in the
payer and fax portals. Never look for native OS file dialogs."""

EXECUTOR_NOTE = ENV_NOTE + """
Your tools here: click, type, scroll, drag_and_drop, hotkey, hold_and_press, wait, screenshot, chrome_cdp
(JavaScript in the current page), the milestone tools, done and fail. Use chrome_cdp for READING information only;
all interaction (navigating, filling forms, clicking buttons, submitting) must go through the GUI tools."""

GATE_NOTE = ENV_NOTE + """
Your tools here: screenshot, probe_chrome_cdp (read-only JavaScript in the current page), web_search, web_fetch,
click, type, scroll, hotkey, hold_and_press, wait, report_feasible and report_infeasible. Do not complete or submit
anything while probing: the executor starts from the page state you leave."""

PLANNER_NOTE = ENV_NOTE + """
Milestones should name the portal state that must hold at the end (records, form fields, notes, submissions and
their confirmation numbers), since the grader checks the portals' saved state."""

GUIDANCE_NOTE = ("(This guidance was written for another harness: where it names actions such as click_coord, "
                 "type_text, scroll or navigate_to, use your own tools for the same operation.)")

JS_SCHEMA = {
    "name": "chrome_cdp",
    "description": (
        "Evaluate JavaScript in the current browser page (the portal you see) and return the result, JSON-serialized. "
        "Give an expression (e.g. `document.title`) or a function body that ends with `return ...`. Page state "
        "(DOM, localStorage, JS globals) is the live page's. Use this for READING information only — all "
        "interaction (navigating, filling forms, clicking, submitting) must be done via the GUI tools."),
    "input_schema": {"type": "object", "properties": {"code": {
        "type": "string", "description": "JavaScript expression or function body to evaluate in the page."}},
        "required": ["code"]},
}
SCREENSHOT_SCHEMA = {
    "name": "screenshot",
    "description": "Capture a fresh screenshot of the browser page and return it as an image. Use this to re-check "
                   "the page after an action whose visual effect you need to confirm before proceeding.",
    "input_schema": {"type": "object", "properties": {}, "required": []},
}
EXECUTOR_TOOL_NAMES = set(PAGE_GUI_TOOLS) | {"screenshot", "chrome_cdp", "done", "fail"} | set(pexec.PLAN_TOOLS)
GATE_TOOL_NAMES = {"screenshot", "probe_chrome_cdp", "web_search", "web_fetch", "click", "type", "scroll", "hotkey",
                   "hold_and_press", "wait", "report_feasible", "report_infeasible"}
TASK_TYPES = {"emr": "prior_auth", "denial": "appeals_denials", "fax": "dme"}
PLANNING = ("pointer", "closurefirst")


def _with_schema(tools, replacements: dict) -> list:
    return [ptools.Tool(schema=replacements[t.schema["name"]]) if t.schema["name"] in replacements else t
            for t in tools]


def executor_functions() -> list[dict]:
    tools = [t for t in pexec.EXECUTOR_TOOLS if t.schema["name"] in EXECUTOR_TOOL_NAMES]
    tools = _with_schema(tools, {"chrome_cdp": JS_SCHEMA, "screenshot": SCREENSHOT_SCHEMA})
    assert {t.schema["name"] for t in tools} == EXECUTOR_TOOL_NAMES, "executor tool set changed upstream"
    text = json.dumps([t.schema for t in tools])
    edited = 0
    for old, new in pexec.SCHEMA_EDITS:
        edited += text.count(old)
        text = text.replace(old, new)
    assert edited, "no coordinate wording found in the executor tool schemas"
    return [{"type": "function", "function": {"name": s["name"], "description": s["description"],
                                              "parameters": s["input_schema"]}} for s in json.loads(text)]


class HABExecutor(pexec.OpenExecutor):
    """OpenExecutor with HAB's tool set: GUI tools run on the page at once (one harness step each)."""

    def __init__(self, model: str, base_url: str, **kwargs):
        super().__init__(model, base_url, **kwargs)
        self.scale = scaler(pexec.SPACE)  # 0-999 grid -> viewport, clamped
        self.functions = executor_functions()
        self.system = pexec.system_prompt(self.functions) + EXECUTOR_NOTE + view_note(self.plan_view)
        self.page: Optional[PageHandle] = None

    def reset(self):
        super().reset()
        self.calls: list[dict] = []  # every tool call with its input, for auditing (e.g. JS that writes page state)

    def _dispatch(self, call: dict, state: AgentState):
        action, result = self._dispatch_one(call, state)
        plan = state.plan
        idx = plan.current_milestone_idx if plan else None
        current = plan.milestones[idx].description if plan and idx is not None and idx < len(plan.milestones) else ""
        self.calls.append({"step": state.step_count, "tool": call["name"], "milestone": idx,
                           "checkpoint": current.startswith("Checkpoint:"),
                           "input": json.dumps(call["input"], default=str)[:4000], "parse_error": call["error"],
                           "result": (result.error and f"Error: {result.error}" or result.output or "")[:1000]})
        return action, result

    def _dispatch_one(self, call: dict, state: AgentState):
        name, inp = call["name"], call["input"]
        if call["error"]:
            return None, ToolResult(error=call["error"])
        if name in PAGE_GUI_TOOLS:
            return self.page.gui(name, inp, self.scale), ToolResult(output=pexec.GUI_RESULT_TEXT)
        if name in ("done", "fail") or name in pexec.PLAN_TOOLS:
            return super()._dispatch(call, state)
        if name == "screenshot":
            b64 = process_image(self.page.screenshot())
            return None, ToolResult(output="Screenshot captured.", base64_data=b64, media_type="image/png")
        if name == "chrome_cdp":
            return None, self.page.javascript(inp.get("code", ""))
        self.unknown_tools.append(name)
        return None, ToolResult(error=f"Unknown tool: {name}")


class HABGate(FeasibilityGate):
    """The feasibility gate probing the page (GUI tools act on it and answer with a fresh screenshot)."""

    def __init__(self, page: PageHandle, model: str = CLAUDE_MODEL, effort: str = "high", max_steps: int = 20):
        self.env, self.knowledge, self.page = None, None, page
        self.scale = scaler(CLAUDE_SPACE)
        tools = _with_schema([t for t in GATE_TOOLS if t.schema["name"] in GATE_TOOL_NAMES],
                             {"probe_chrome_cdp": {**JS_SCHEMA, "name": "probe_chrome_cdp"},
                              "screenshot": SCREENSHOT_SCHEMA})
        assert {t.schema["name"] for t in tools} == GATE_TOOL_NAMES, "gate tool set changed upstream"
        self.llm = ClaudeToolLoop("feasibility_gate", FEASIBILITY_GATE_SYSTEM_PROMPT + GATE_NOTE, tools, model, effort,
                                  max_steps)

    def _shot(self, text: str) -> ToolResult:
        return ToolResult(output=text, base64_data=resize_and_encode_png(self.page.screenshot(), CLAUDE_SPACE),
                          media_type="image/png")

    def _dispatch(self, name: str, inp: dict):
        if name in ("report_feasible", "report_infeasible", "web_search", "web_fetch", "wait"):
            return super()._dispatch(name, inp)
        if name in PAGE_GUI_TOOLS:
            self.page.gui(name, inp, self.scale)
            time.sleep(1)
            return None, self._shot("GUI action executed. A fresh screenshot follows.")
        if name == "screenshot":
            return None, self._shot("Screenshot captured.")
        if name == "probe_chrome_cdp":
            return None, self.page.javascript(inp.get("code", ""))
        return None, ToolResult(error=f"Unknown tool: {name}")


class _NoKnowledge:
    def format_for_prompt(self, categories=None) -> str:
        return ""


class HABPlanner(Planner):
    def __init__(self, model: str = CLAUDE_MODEL, effort: str = "max"):
        super().__init__(_NoKnowledge(), model, effort)
        self.llm.system += PLANNER_NOTE


def task_instruction(observation: Dict[str, Any], prompt_mode: PromptMode, benchmark_date: bool = False) -> str:
    """The goal, plus (general mode) the same portal guidance HAB's CUA agents get in their system prompt.
    benchmark_date: add HAB's date line, which HAB's own prompts put right after the objective (off in the 11-12 run)."""
    goal = str(observation.get("goal") or "").strip() or "Complete the browser task."
    if benchmark_date:
        goal = f"{goal}\n{BENCHMARK_DATE_PROMPT_TEXT}"
    if prompt_mode == PromptMode.ZERO_SHOT:
        return goal
    if prompt_mode != PromptMode.GENERAL:
        raise ValueError(f"PointerHABAgent supports prompt modes zero_shot and general, not {prompt_mode.value}")
    hints = get_hints_for_task(portal=observation.get("task_portal"),
                               task_type=observation.get("task_challenge_type") or observation.get("task_category"),
                               action_space="coordinate", env_base_url=observation.get("env_base_url")).strip()
    if not hints:
        return goal
    return f"{goal}\n\n<HEALTHCARE_WORKFLOW_GUIDANCE>\n{GUIDANCE_NOTE}\n{hints}\n</HEALTHCARE_WORKFLOW_GUIDANCE>"


class PointerHABAgent(BaseAgent):
    def __init__(self, name: str = "PointerHABAgent", model: str = "Qwen3.8-27B",
                 base_url: str = "http://127.0.0.1:8000/v1", claude_model: str = CLAUDE_MODEL,
                 gate_effort: str = "high", planner_effort: str = "max", use_gate: bool = True,
                 wall_minutes: float = 180, out_dir: Optional[str] = None, planning: str = "pointer",
                 benchmark_date: bool = False, graph_samples: int = 1, graph_review: bool = False,
                 graph_derived: bool = True, closure_rule: str = "exact", plan_view: Optional[str] = None,
                 closure_graph: str = "typed", result_checks: str = "inline",
                 prompt_mode: PromptMode = PromptMode.GENERAL,
                 observation_mode: ObservationMode = ObservationMode.SCREENSHOT_ONLY,
                 action_space: ActionSpace = ActionSpace.COORDINATE, **executor_kwargs):
        super().__init__(name=name, use_message_history=False)
        self.model, self.base_url, self.claude_model = model, base_url, claude_model
        self.gate_effort, self.planner_effort, self.use_gate = gate_effort, planner_effort, use_gate
        if planning not in PLANNING:
            raise ValueError(f"planning must be one of {PLANNING}, got {planning!r}")
        self.planning, self.benchmark_date = planning, bool(benchmark_date)
        self.closure_options = {"graph_samples": int(graph_samples), "graph_review": bool(graph_review),
                                "graph_derived": bool(graph_derived), "rule": closure_rule,
                                # stage-2 graph: typed constraints + rules (12-01 default) | base (all runs before)
                                "graph_mode": closure_graph,
                                # post-commit result checks: inline in the commit milestone (12-01 default) | own
                                # milestone (no effect on base graphs, which have no constraint types)
                                "result_checks": result_checks}
        self.wall_seconds = float(wall_minutes) * 60
        self.out_dir = out_dir or os.environ.get("POINTER_HAB_OUT")
        self.prompt_mode, self.observation_mode, self.action_space = prompt_mode, observation_mode, action_space
        self.executor_kwargs = executor_kwargs
        # what the executor sees of the plan: closurefirst shows only the current milestone (+ case file), 11-26
        self.plan_view = plan_view or ("current" if planning == "closurefirst" else "full")
        self.executor = HABExecutor(model, base_url, plan_view=self.plan_view, **executor_kwargs)
        self._ctx = None
        self._finished = False

    # -- HAB episode wiring ---------------------------------------------------------------

    def reset(self):
        super().reset()
        self._finished = False

    def on_episode_start(self, task_goal: str):
        self._finished = False

    def configure_episode(self, ctx):
        self._ctx = ctx

    # -- the episode ------------------------------------------------------------------------

    def get_action(self, observation: Dict[str, Any], trace) -> str:
        if self._finished:
            trace.update(model_action="done()", model_key_info="Pointer episode already finished")
            return "done()"
        self._finished = True
        if self._ctx is None or self._ctx.page is None:
            raise RuntimeError("PointerHABAgent needs the Playwright page (EpisodeContext.page)")
        page = PageHandle(self._ctx.page, self._ctx.context)
        budget = int(self._ctx.step_limit or 50)
        task_id = str(observation.get("task_id") or "task")
        out = self._task_dir(task_id)
        instruction = task_instruction(observation, self.prompt_mode, self.benchmark_date)
        state = AgentState()
        self.executor.reset()
        self.executor.page = page
        gate, planner = None, None
        report: Dict[str, Any] = {"planning": self.planning, "plan_view": self.plan_view,
                                  "benchmark": "healthadminbench", "task_id": task_id,
                                  "benchmark_date": self.benchmark_date,
                                  "gate": None, "plan": None, "decision": None, "phase_seconds": {},
                                  "step_limit": budget, "wall_limit_s": self.wall_seconds,
                                  "prompt_mode": self.prompt_mode.value, "instruction": instruction}
        traj: list[dict] = []
        start = time.monotonic()
        stopped_by, error = None, None
        try:
            shot = page.screenshot()
            if out:
                (out / "step_000.png").write_bytes(shot)
            if self.use_gate:
                t0 = time.monotonic()
                gate = HABGate(page, self.claude_model, self.gate_effort)
                verdict = gate.run(instruction, shot)
                report["phase_seconds"]["gate"] = time.monotonic() - t0
                report["gate"] = {"infeasible": verdict.infeasible, "reason": verdict.reason}
                logger.info(f"=== GATE: {'INFEASIBLE' if verdict.infeasible else 'FEASIBLE'} ===\n{verdict.reason}")
                if verdict.infeasible:
                    report["decision"] = {"by": "gate", "action": "FAIL", "reason": verdict.reason}
                    stopped_by = "gate"
                shot = page.screenshot()
            if stopped_by is None:
                t0 = time.monotonic()
                if self.planning == "closurefirst":
                    planner = HABClosurePlanner(_NoKnowledge(), self.claude_model, self.planner_effort,
                                                **self.closure_options)
                else:
                    planner = HABPlanner(self.claude_model, self.planner_effort)
                state.plan = planner.run(instruction, shot)
                report["phase_seconds"]["planner"] = time.monotonic() - t0
                report["plan"] = state.plan.to_dict()
                logger.info(f"=== PLAN ===\n{state.plan.format()}")
                state.phase = Phase.EXECUTING
            while stopped_by is None:
                if state.step_count >= budget:
                    stopped_by = "step_limit"
                    break
                if time.monotonic() - start >= self.wall_seconds:
                    stopped_by = "wall_time"
                    break
                state.step_count += 1
                action, state = self.executor.run(instruction, state, process_image(page.screenshot()))
                entry = {"step_num": state.step_count, "url": page.page.url, "t": time.monotonic() - start,
                         "response": pexec.strip_thinking(self.executor.last_response)[:2000], **self.step_extra()}
                if action is None:
                    entry["action"] = "WAIT"
                elif isinstance(action, ExecutorAction):
                    code = "DONE" if action.decision == ExecutorDecision.DONE else "FAIL"
                    entry["action"] = code
                    report["decision"] = {"by": "executor", "action": code, "reason": action.reason}
                    stopped_by = code.lower()
                else:
                    entry["action"] = action
                    if self._ctx.action_logger:
                        self._ctx.action_logger(f"pointer.{action}")
                traj.append(entry)
                trace.internal_steps.append({"step": state.step_count, "action": entry["action"], "url": entry["url"]})
                if out:
                    (out / f"step_{state.step_count:03d}.png").write_bytes(page.screenshot())
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            stopped_by = "error"
            logger.exception("Pointer episode failed")
            raise
        finally:
            seconds = time.monotonic() - start
            ex = self.executor
            report.update({
                "claude_model": self.claude_model, "gate_effort": self.gate_effort,
                "planner_effort": self.planner_effort, "executor_model": self.model,
                "final_plan": state.plan.to_dict() if state.plan else None, "steps": state.step_count,
                "executor_calls": len(ex.stats), "tool_counts": dict(ex.tool_counts),
                "unknown_tools": ex.unknown_tools, "compactions": ex.compactions, "executor_tool_calls": ex.calls,
                "gate_usage": gate.llm.usage_totals() if gate else None,
                "gate_transcript": gate.llm.transcript if gate else None,
                "planner_usage": planner.usage_totals() if planner else None,
                "closure_plan": planner.info if isinstance(planner, HABClosurePlanner) else None,
                "stopped_by": stopped_by, "error": error, "seconds": seconds,
                **self.extra_report(),
            })
            if out:
                (out / "pointer.json").write_text(json.dumps(report, indent=2, default=str))
                (out / "status.json").write_text(json.dumps({
                    "seconds": seconds, "steps": state.step_count, "stopped_by": stopped_by, "error": error,
                    "inference": ex.stats}, indent=2, default=str))
                with open(out / "traj.jsonl", "w") as f:
                    for entry in traj:
                        f.write(json.dumps(entry, default=str) + "\n")
        final = (report.get("decision") or {}).get("action") or stopped_by
        trace.update(model_action="done()", model_key_info=f"Pointer finished: {final} after {state.step_count} steps",
                     model_raw_response=pexec.strip_thinking(self.executor.last_response)[:4000],
                     pointer_stopped_by=stopped_by, pointer_steps=state.step_count)
        return "done()"

    def step_extra(self) -> dict:
        """Extra fields for each traj.jsonl entry (subclasses, e.g. the observer arm)."""
        return {}

    def extra_report(self) -> dict:
        """Extra fields for pointer.json (subclasses)."""
        return {}

    def _task_dir(self, task_id: str) -> Optional[Path]:
        if not self.out_dir:
            return None
        kind = TASK_TYPES.get(task_id.split("-", 1)[0], "other")
        out = Path(self.out_dir) / kind / task_id
        if out.exists():  # an earlier attempt of this run (HAB retry): keep it aside
            out.rename(out.with_name(f"{task_id}.attempt-{int(time.time())}"))
        out.mkdir(parents=True, exist_ok=True)
        return out


AGENT_SPECS = [
    AgentSpec("pointer", "hab_pointer.agent:PointerHABAgent", model_id=None, transport="pointer-vllm+bedrock",
              forced_observation_mode=ObservationMode.SCREENSHOT_ONLY, forced_action_space=ActionSpace.COORDINATE),
]
