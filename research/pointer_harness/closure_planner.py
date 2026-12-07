"""Constraint Closure planning as a drop-in for Pointer's milestone planner (the closurefirst arm).

The closurefirst arm is the Pointer harness unchanged (feasibility gate, knowledge bank, open-model executor
with upstream's prompts, tools and milestone tools); only this planning module differs. It runs the closure
pipeline (constraint_closure.planner: planner -> dependency graph generator, on the same Claude model as
Pointer's planner, effort high: at max, Sonnet 5.5 used its whole 32k budget thinking and never wrote the JSON,
3/3 attempts, 2026-11-02), orders the actions with ClosureFirst and places each VERIFY right after the last
step that can change its constraint (closure.build_schedule), and hands the schedule to the executor as a
Pointer Plan: one milestone per action, and one checkpoint milestone per run of consecutive VERIFY steps.
There is no ledger tool (that would change the executor's prompt and tools), so closure is encoded only in the
milestone order and wording.

Tuned for this executor (2026-11-02; dev = 12 OSWorld tasks outside pilot_multi30, graph scores on ClosureBench):
- stage 1 (MILESTONE_PLANNER_PROMPT): actions are outcome milestones in Pointer's planner style (end states,
  mechanism left open, file + live-GUI coverage) instead of click-level steps; constraints name the graded
  artifact and say how to check it on that artifact (code probes where the state is on disk)
- stage 2: derived constraints (copies/exports/summaries) inherit their sources' writers (ClosureBench D recall
  0.95 -> 0.99, precision 0.93 -> 0.85; without a ledger a missed edge cannot be repaired at run time)
- ordering: the exact optimum with ties broken toward the planner order (rule "exact"), and actions that write
  no constraint stay where the planner put them instead of moving last
"""
from __future__ import annotations

import logging
import time
from typing import Optional

from constraint_closure.closure import build_schedule
from constraint_closure.graph import COMMIT, READ, VERIFY, TaskGraph
from constraint_closure.optimizer import EXACT_RULE
from constraint_closure.planner import ClaudeClient, _claude_block, _extract_json, plan_task
from constraint_closure.prompts import PLANNER_RETRIES
from pointer.types import Milestone, Plan
from pointer.utils import resize_and_encode_png

from .claude_agents import CLAUDE_MODEL, CLAUDE_SPACE, make_bedrock_client

logger = logging.getLogger("desktopenv.agent")

POLICY = "closurefirst"

MILESTONE_PLANNER_PROMPT = """You plan tasks for an executor working on an Ubuntu VM. You do not act; you output a JSON plan
of CONSTRAINTS (what the finished result must satisfy) and ACTIONS (milestones). The executor has GUI tools and also
code tools (python, bash, file reading, Chrome DevTools), and decides the "how" itself.

## Constraints
Every condition the finished result must satisfy, explicit or implied by the task: exact values, names, formats,
file paths and file types, recipients, settings, "saved", "nothing else changed". The task may be judged on files on
disk, app or shell config, AND the live GUI, so cover whichever the task implies.
- description: one concrete, checkable condition naming the artifact (exact path, app, sheet, setting).
- check: how to confirm it on the actual artifact. When the state lives on disk or in a config file, prefer a
  code probe (open the saved file with python, read the config); use the screen only for live GUI state.
- weight: 3 = the task fails without it, 2 = important, 1 = minor.
- required_for: ids of "commit" actions that must not happen until it is confirmed; never edit/navigate/read ones.

## Actions (milestones)
Milestones are checkpoints, not step-by-step instructions. Each describes a STATE the world should be in.
- Describe an outcome, not a procedure: "/home/user/Desktop/report.xlsx has a pivot table on Sheet2 counting
  Invoice No." -- not "click Insert > Pivot Table, then drag Invoice No. into Rows".
- Name the concrete artifact or setting. Leave the mechanism open (GUI, code or config file) unless the task
  requires one; if several routes exist, mention them briefly as options.
- As many as the task needs: 2-3 for simple tasks, more for multi-application tasks. Do not pad the list with
  artificial sub-milestones or UI states ("the Insert menu is open"), and do not merge genuinely distinct outcomes.
- GUI applications are judged on BOTH the saved file and the live GUI, which must agree. If a file is edited by code
  while its app has it open, the target state includes the app being closed before and reopened after the edit.
  When the task involves a GUI application, end with the milestone "the application is open and visibly showing
  the completed work; the on-screen view matches the saved file".
- kind: navigate (opens/finds things, changes nothing the task cares about), read (only gathers information),
  edit (changes state), commit (irreversible or finalizing: send, submit, delete, purchase, upload, final save/export).
- Do NOT add milestones that check or verify constraints: checkpoints are scheduled automatically.
- Do NOT list dependencies: a separate step derives them.

## Feasibility
Some tasks need hardware, software versions, features or services this VM or the world does not have. If you
strongly suspect the task is infeasible, set infeasible_reason to a brief reason, and still give your best plan.
Leave it out when the task looks doable.

Output ONLY a JSON object, no prose:
{
  "constraints": [{"id": "C1", "description": "...", "weight": 3, "check": "...", "required_for": ["A4"]}],
  "actions": [{"id": "A1", "description": "...", "kind": "edit"}],
  "infeasible_reason": null
}

Example task: "Fill in the Q3 numbers in ~/budget.xlsx, keep the total under $10,000 and email the PDF to Alice."
{
  "constraints": [
    {"id": "C1", "description": "~/budget.xlsx holds the Q3 numbers and is saved", "weight": 3, "check": "open the saved xlsx with openpyxl and read the Q3 cells", "required_for": []},
    {"id": "C2", "description": "The total in ~/budget.xlsx is below $10,000", "weight": 3, "check": "read the total cell of the saved file", "required_for": ["A4"]},
    {"id": "C3", "description": "~/budget.pdf is an export of the final spreadsheet", "weight": 2, "check": "extract the PDF text and compare it with the sheet", "required_for": ["A4"]},
    {"id": "C4", "description": "The email to Alice has budget.pdf attached", "weight": 3, "check": "the compose window shows Alice's address and the attachment", "required_for": ["A4"]}
  ],
  "actions": [
    {"id": "A1", "description": "~/budget.xlsx contains the Q3 numbers, total under $10,000, saved", "kind": "edit"},
    {"id": "A2", "description": "~/budget.pdf exists, exported from the final spreadsheet", "kind": "edit"},
    {"id": "A3", "description": "A new email to Alice is open in Thunderbird with budget.pdf attached", "kind": "edit"},
    {"id": "A4", "description": "The email to Alice has been sent", "kind": "commit"}
  ]
}"""

# Checks come right after a constraint closes, often before the file is saved (content closes before the save),
# so they point at the file only once it is on disk (dev audit 2026-11-02: openpyxl checks planned before the save)
CHECKPOINT_TEXT = ("Checkpoint: confirm that {items}. Check the actual result: read files and settings with code once "
                   "they are saved to disk; check anything not saved yet in the open application. If anything does not "
                   "hold, fix it now. No later milestone should change these.")


class StreamingClaudeClient(ClaudeClient):
    """ClaudeClient with Pointer's call settings: streamed (a max-effort thinking turn can outlast a plain
    request's timeout), the same max_tokens as Pointer's planner, and its retry loop."""

    def __init__(self, client=None, effort: Optional[str] = "high", max_tokens: int = 32000):
        super().__init__(client, effort=effort, thinking_tokens=0)
        self.max_tokens = max_tokens
        self.seconds: list[float] = []

    def complete(self, model_id: str, system: str, content: list, max_tokens: int,
                 temperature: Optional[float] = None) -> str:
        if self.client is None:
            self.client = make_bedrock_client()
        extra = {"temperature": temperature} if temperature is not None else {}
        if self.effort:
            extra["output_config"] = {"effort": self.effort}
        messages = [{"role": "user", "content": [_claude_block(b) for b in content]}]
        last = None
        for attempt in range(5):
            start = time.monotonic()
            try:
                with self.client.messages.stream(model=model_id, max_tokens=max(max_tokens, self.max_tokens),
                                                 system=system, messages=messages, **extra) as stream:
                    resp = stream.get_final_message()
                break
            except Exception as e:  # throttling, transient 5xx; the SDK already retried
                last = e
                logger.warning(f"[closure_planner] Claude call failed ({attempt + 1}/5): {e}")
                time.sleep(2 ** (attempt + 1))
        else:
            raise RuntimeError(f"[closure_planner] all Claude attempts failed: {last}")
        self.seconds.append(time.monotonic() - start)
        self.usage.append(resp.usage.model_dump())
        if resp.stop_reason in ("max_tokens", "refusal"):
            raise RuntimeError(f"{model_id} stopped with {resp.stop_reason} before answering")
        return "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")


def checkpoint_text(steps, graph: TaskGraph, template: str = CHECKPOINT_TEXT) -> str:
    """One milestone for a run of consecutive VERIFY steps."""
    cons = {c.id: c for c in graph.constraints}
    items = []
    for s in steps:
        c = cons[s.verifies]
        items.append(c.description.rstrip(".") + (f" (check: {c.check.rstrip('.')})" if c.check else ""))
    if len(items) == 1:
        return template.format(items=items[0])
    return template.format(items="; ".join(f"({i}) {t}" for i, t in enumerate(items, 1)))


INLINE_RESULT_TEXT = " Then confirm on the page that {items}."


def milestones(schedule, graph: TaskGraph, checkpoint: str = CHECKPOINT_TEXT, read_suffix: str = "",
               inline_results: frozenset = frozenset()) -> list[str]:
    """read_suffix is appended to every read milestone (HAB: record the facts read into the plan).
    inline_results: constraint ids whose check, when it is the whole run of VERIFY steps right after a commit, is
    appended to that commit's milestone ("Then confirm on the page that ...") instead of a checkpoint milestone of
    its own (HAB: "submitted once, confirmation shown" can only be confirmed after the click, and a separate
    milestone costs an extra milestone transition per commit)."""
    out, run = [], []
    cons = {c.id: c for c in graph.constraints}
    for s in schedule.steps + [None]:
        if s is not None and s.kind == VERIFY:
            run.append(s)
            continue
        if run:
            prev = schedule.steps[schedule.steps.index(run[0]) - 1] if schedule.steps.index(run[0]) else None
            if (inline_results and prev is not None and prev.kind == COMMIT and out
                    and all(v.verifies in inline_results for v in run)):
                items = "; ".join(cons[v.verifies].description.rstrip(".") for v in run)
                out[-1] = out[-1].rstrip() + INLINE_RESULT_TEXT.format(items=items)
            else:
                out.append(checkpoint_text(run, graph, checkpoint))
            run = []
        if s is None:
            break
        text = s.description
        if s.kind == READ and read_suffix:
            text = text.rstrip() + " " + read_suffix
        if s.kind == COMMIT and any(st.kind == VERIFY for st in schedule.steps[:schedule.steps.index(s)]):
            text += " (only once the checkpoints above hold)"
        out.append(text)
    return out


def schedule_plan(instruction: str, graph: TaskGraph, rule: str = EXACT_RULE,
                  infeasible_reason: Optional[str] = None, checkpoint: str = CHECKPOINT_TEXT,
                  read_suffix: str = "", inline_results: frozenset = frozenset()) -> tuple[Plan, dict]:
    schedule = build_schedule(graph, POLICY, rule, unrelated_in_place=True)
    plan = Plan(task_instruction=instruction,
                milestones=[Milestone(t) for t in milestones(schedule, graph, checkpoint, read_suffix,
                                                              inline_results)],
                infeasible_reason=infeasible_reason)
    info = {"order": schedule.order, "planner_order": schedule.planner_order,
            "closure_point": schedule.closure_point, "required_for": schedule.required_for,
            "objective": schedule.objective, "planner_objective": schedule.planner_objective,
            "warnings": schedule.warnings, "steps": [s.id for s in schedule.steps]}
    return plan, info


def planner_prompt() -> str:
    # Pointer's planner prompt ends with today's date too
    return MILESTONE_PLANNER_PROMPT + f"\n\nToday is {time.strftime('%A, %B %d, %Y')}"


class ClosurePlanner:
    """Same interface as claude_agents.Planner: run(instruction, screenshot_png) -> Plan, usage_totals().
    Benchmark ports (HAB) override the class attributes: the stage-1 prompt, checkpoint wording, read suffix."""

    checkpoint = CHECKPOINT_TEXT
    read_suffix = ""

    def planner_system(self) -> str:
        return planner_prompt()

    def graph_system(self) -> Optional[str]:
        """Stage-2 (dependency graph) prompt; None = the shared GRAPH_SYSTEM_PROMPT (OSWorld)."""
        return None

    def inline_results(self, adjust: dict) -> frozenset:
        """Constraint ids whose post-commit check goes into the commit milestone (none on OSWorld)."""
        return frozenset()

    def adjust_graph(self, graph: TaskGraph, graph_raw: str = "") -> tuple[TaskGraph, dict]:
        """Benchmark-specific graph post-processing before scheduling (none on OSWorld). graph_raw is the stage-2
        reply (benchmark ports may read extra fields from it)."""
        return graph, {}

    def __init__(self, knowledge, model: str = CLAUDE_MODEL, effort: str = "high", graph_samples: int = 1,
                 graph_review: bool = False, rule: str = EXACT_RULE, graph_derived: bool = True, client=None):
        self.knowledge, self.model, self.rule = knowledge, model, rule
        self.graph_samples, self.graph_review, self.graph_derived = graph_samples, graph_review, graph_derived
        self.client = StreamingClaudeClient(client, effort=effort)
        self.info: dict = {}

    def run(self, instruction: str, screenshot_png: Optional[bytes]) -> Plan:
        kb = self.knowledge.format_for_prompt() if self.knowledge else ""
        task = instruction + (f"\n\n{kb}" if kb else "")  # Pointer's planner gets the same knowledge
        shot = None
        if screenshot_png:
            data = resize_and_encode_png(screenshot_png, CLAUDE_SPACE)  # base64, as Pointer's planner sees it
            shot = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}
        try:
            graph, info = plan_task(self.client, self.model, task, shot, retries=PLANNER_RETRIES,
                                    log=lambda m: logger.warning(f"Closure planning: {m}"),
                                    graph_samples=self.graph_samples, graph_review=self.graph_review,
                                    graph_derived=self.graph_derived, planner_system=self.planner_system(),
                                    graph_system=self.graph_system())
        except Exception as e:  # same fallback as Pointer's planner when it never submits a plan
            logger.error(f"Closure planning failed; single-milestone fallback plan: {e}")
            self.info = {"error": str(e)}
            return Plan(task_instruction=instruction, milestones=[Milestone(f"Complete the task: {instruction}")])
        try:
            infeasible = str(_extract_json(info["planner_raw"]).get("infeasible_reason") or "").strip() or None
        except ValueError:
            infeasible = None
        raw_graph = graph
        graph, adjust = self.adjust_graph(graph, info.get("graph_raw", ""))
        plan, schedule = schedule_plan(instruction, graph, self.rule, infeasible, self.checkpoint, self.read_suffix,
                                       self.inline_results(adjust))
        self.info = info | {"graph": graph.to_dict(), "schedule": schedule, "rule": self.rule,
                            **({"graph_before_adjust": raw_graph.to_dict(), "adjust": adjust} if adjust else {}),
                            "graph_samples": self.graph_samples, "graph_review": self.graph_review,
                            "graph_derived": self.graph_derived, "infeasible_reason": infeasible}
        for w in info["notes"] + schedule["warnings"]:
            logger.warning(f"Closure planning: {w}")
        return plan

    def usage_totals(self) -> dict:
        totals: dict[str, float] = {"calls": len(self.client.usage), "seconds": sum(self.client.seconds)}
        for u in self.client.usage:
            for k, v in u.items():
                if isinstance(v, (int, float)):
                    totals[k] = totals.get(k, 0) + v
        return totals
