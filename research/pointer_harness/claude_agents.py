"""Pointer's feasibility gate and milestone planner on Claude (Bedrock), with upstream's prompts and tools.

Upstream runs both on Claude Sonnet 4.6 (gate effort high, planner max). Here the model is a parameter
(default Sonnet 5.5, the standing choice for every planning stage of this project). The tool loop is a port of
upstream LLMClient.generate_and_process + the agents' _execute_step: thinking blocks are passed back unchanged,
a reply without tool calls gets "Please use your tools to proceed.", and the first tool that returns a
verdict or plan ends the loop. The gate's web_search / web_fetch call the Parallel API as upstream does
(PARALLEL_API_KEY, in OSWorld/.env). Deviations: the history is append-only, without upstream's pruning of old screenshots (gate 5, planner 3) or its "." text
after a trailing thinking block, because Sonnet 5.5 checks that replayed thinking comes with unedited history
(the gate's 20 steps of 1280x720 screenshots fit its context); a refusal ends the loop like a spent budget.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Optional

from pointer import tools as ptools
from pointer.prompts import FEASIBILITY_GATE_SYSTEM_PROMPT, PLANNER_SYSTEM_PROMPT
from pointer.types import FeasibilityResult, Milestone, Plan
from pointer.utils import ToolResult, _make_api_tool_result, resize_and_encode_png

from .gui import gui_code, scaler
from .vm import run_tool

logger = logging.getLogger("desktopenv.agent")

CLAUDE_MODEL = "global.anthropic.claude-sonnet-5-5"
# Claude's GUI coordinates stay in upstream's 1280x720 space (screenshots are resized to it)
CLAUDE_SPACE = (1280, 720)

GATE_TOOLS = [ptools.PROBE_BASH, ptools.PROBE_PYTHON, ptools.PROBE_CHROME_CDP, ptools.READ_FILE,
              ptools.LIST_WINDOWS, ptools.SCREENSHOT, ptools.WEB_SEARCH, ptools.WEB_FETCH, ptools.CLICK, ptools.TYPE,
              ptools.SCROLL, ptools.HOTKEY,
              ptools.HOLD_AND_PRESS, ptools.WAIT, ptools.OPEN, ptools.SWITCH_APPLICATIONS,
              ptools.REPORT_FEASIBLE, ptools.REPORT_INFEASIBLE]
def make_bedrock_client():
    from anthropic import AnthropicBedrock
    return AnthropicBedrock(aws_access_key=os.getenv("AWS_ACCESS_KEY_ID"),
                            aws_secret_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
                            aws_region=os.getenv("AWS_DEFAULT_REGION") or os.getenv("AWS_REGION"), max_retries=4)


class ClaudeToolLoop:
    """One agent role's conversation with Claude: tools, image pruning, usage."""

    def __init__(self, name: str, system: str, tools: list, model: str = CLAUDE_MODEL, effort: str = "high",
                 max_steps: int = 20, max_tokens: int = 32000, client=None):
        self.name, self.system, self.model, self.effort = name, system, model, effort
        self.tools = [t.schema for t in tools]
        self.max_steps, self.max_tokens = max_steps, max_tokens
        self.client = client
        self.messages: list[dict] = []
        self.usage: list[dict] = []  # per call: tokens, seconds, tools
        self.transcript: list[dict] = []  # text + tool calls + results, for the task report

    def _create(self):
        if self.client is None:
            self.client = make_bedrock_client()
        last = None
        for attempt in range(5):
            try:
                # Streamed: a long thinking turn at high effort can outlast a plain request's timeout
                with self.client.messages.stream(model=self.model, max_tokens=self.max_tokens, system=self.system,
                                                 tools=self.tools, messages=self.messages,
                                                 output_config={"effort": self.effort}) as stream:
                    return stream.get_final_message()
            except Exception as e:  # throttling, transient 5xx; the SDK already retried 4 times
                last = e
                logger.warning(f"[{self.name}] Claude call failed ({attempt + 1}/5): {e}")
                time.sleep(2 ** (attempt + 1))
        raise RuntimeError(f"[{self.name}] all Claude attempts failed: {last}")

    def run(self, prompt: str, screenshot_png: Optional[bytes], dispatch: Callable[[str, dict], tuple[Any, ToolResult]],
            note: str = "\nThe current screenshot is attached.") -> Any:
        """Loop until a tool returns a final value (returned) or max_steps runs out (None)."""
        content: list[dict] = []
        if screenshot_png:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                        "data": resize_and_encode_png(screenshot_png, CLAUDE_SPACE)}})
            prompt += note
        content.append({"type": "text", "text": prompt})
        self.messages = [{"role": "user", "content": content}]
        for _ in range(self.max_steps):
            start = time.monotonic()
            response = self._create()
            params = [{k: v for k, v in b.model_dump().items() if v is not None} for b in response.content]
            if response.stop_reason == "refusal":
                logger.warning(f"[{self.name}] Claude refused: {getattr(response, 'stop_details', None)}")
                self.usage.append({"seconds": time.monotonic() - start, "stop_reason": "refusal",
                                   "usage": response.usage.model_dump(), "tools": []})
                return None
            self.messages.append({"role": "assistant", "content": params})
            calls = [b for b in params if b.get("type") == "tool_use"]
            self.usage.append({"seconds": time.monotonic() - start, "stop_reason": response.stop_reason,
                               "usage": response.usage.model_dump(), "tools": [c["name"] for c in calls]})
            texts = [b["text"] for b in params if b.get("type") == "text" and b.get("text") not in (None, ".")]
            if not calls:
                self.transcript.append({"text": texts})
                self.messages.append({"role": "user", "content": [{"type": "text",
                                                                   "text": "Please use your tools to proceed."}]})
                continue
            results, final = [], None
            for i, call in enumerate(calls):
                value, result = dispatch(call["name"], call.get("input") or {})
                results.append(_make_api_tool_result(_result_dict(result), call["id"]))
                self.transcript.append({"text": texts, "tool": call["name"], "input": call.get("input"),
                                        "output": (result.output or "")[:2000], "error": result.error})
                texts = []
                if value is not None:
                    final = value
                    for rest in calls[i + 1:]:
                        results.append(_make_api_tool_result(
                            {"error": "Not executed: a prior tool returned control."}, rest["id"]))
                    break
            self.messages.append({"role": "user", "content": results})
            if final is not None:
                return final
        return None

    def usage_totals(self) -> dict:
        totals: dict[str, float] = {"calls": len(self.usage), "seconds": 0.0}
        for u in self.usage:
            totals["seconds"] += u["seconds"]
            for k, v in u["usage"].items():
                if isinstance(v, (int, float)):
                    totals[k] = totals.get(k, 0) + v
        return totals


def _result_dict(result: ToolResult) -> dict:
    return {"output": result.output, "error": result.error, "base64_data": result.base64_data,
            "media_type": result.media_type, "system": result.system}


class FeasibilityGate:
    """Upstream agent_feasibility_gate.FeasibilityGate: probe the VM, then report_feasible / report_infeasible."""

    def __init__(self, env, knowledge, model: str = CLAUDE_MODEL, effort: str = "high", max_steps: int = 20,
                 client=None):
        self.env, self.knowledge = env, knowledge
        self.scale = scaler(CLAUDE_SPACE)
        self.llm = ClaudeToolLoop("feasibility_gate", FEASIBILITY_GATE_SYSTEM_PROMPT, GATE_TOOLS, model, effort, max_steps,
                                  client=client)

    def _dispatch(self, name: str, inp: dict):
        if name == "report_feasible":
            return FeasibilityResult(False, inp.get("reason", "")), ToolResult(output="Verdict recorded: feasible.")
        if name == "report_infeasible":
            return FeasibilityResult(True, inp.get("reason", "")), ToolResult(output="Verdict recorded: infeasible.")
        if name == "web_search":
            return None, ptools.web_search(inp.get("query", ""), inp.get("max_results", 5))
        if name == "web_fetch":
            return None, ptools.web_extract(inp.get("urls", []), inp.get("max_chars", 8000))
        if name == "wait":
            seconds = float(inp.get("seconds", 1.0))
            time.sleep(seconds)
            return None, ToolResult(output=f"Waited {seconds}s.")
        code = gui_code(name, inp, self.scale)
        if code is not None:
            # Upstream _exec_gui_on_vm: run the action on the VM now and answer with a fresh screenshot
            ptools.run_python_on_vm(self.env, code)
            time.sleep(1)
            result, _ = ptools.take_screenshot_on_vm(self.env)
            return None, result if not result.error else ToolResult(
                output="GUI action executed. A fresh screenshot follows.")
        return None, run_tool(self.env, name, inp, image_size=CLAUDE_SPACE, native_pdf=True)

    def run(self, instruction: str, screenshot_png: Optional[bytes]) -> FeasibilityResult:
        parts = [f"TASK: {instruction}"]
        kb = self.knowledge.format_for_prompt() if self.knowledge else ""
        if kb:
            parts.append(f"\n{kb}")
        parts.append("\nProbe the VM with the available tools, then call report_feasible or report_infeasible "
                     "exactly once.")
        verdict = self.llm.run("\n".join(parts), screenshot_png, self._dispatch,
                               note="\nThe current desktop screenshot is attached.")
        if verdict is None:
            return FeasibilityResult(infeasible=False, reason="Budget exhausted — defaulting to feasible.")
        return verdict


class Planner:
    """Upstream agent_planner.Planner: one submit_plan call with the milestone list (no replanning: upstream's
    verifier, the only trigger for it, is off in the reported runs)."""

    def __init__(self, knowledge, model: str = CLAUDE_MODEL, effort: str = "max", max_steps: int = 20, client=None):
        self.knowledge = knowledge
        self.instruction = ""
        self.llm = ClaudeToolLoop("planner", PLANNER_SYSTEM_PROMPT, [ptools.SUBMIT_PLAN], model, effort, max_steps,
                                  client=client)

    def _dispatch(self, name: str, inp: dict):
        if name != "submit_plan":
            return None, ToolResult(error=f"Unknown tool: {name}")
        milestones = [Milestone(description=d) for d in inp.get("milestones", [])]
        if len(milestones) > 25:
            return None, ToolResult(output=f"Plan rejected. Too many milestones: {len(milestones)} milestones found. "
                                           "Please check your formatted structure correctly.")
        reason = (inp.get("infeasible_reason") or "").strip() or None
        return (Plan(task_instruction=self.instruction, milestones=milestones, infeasible_reason=reason),
                ToolResult(output="Plan accepted."))

    def run(self, instruction: str, screenshot_png: Optional[bytes]) -> Plan:
        self.instruction = instruction
        kb = self.knowledge.format_for_prompt()
        prompt = f"Task: {instruction}" + (f"\n\n{kb}" if kb else "")
        plan = self.llm.run(prompt, screenshot_png, self._dispatch)
        if plan is None:
            return Plan(task_instruction=instruction, milestones=[Milestone(f"Complete the task: {instruction}")])
        return plan

    def usage_totals(self) -> dict:
        return self.llm.usage_totals()
