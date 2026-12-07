"""Constraint Closure Planning for open models (Qwen / UI-Mate served by vLLM on EC2).

The same planner, optimizer, schedule and ClosureLedger as the Claude agent (agent.py), on top of the
UI-Mate GUI harness used by the open-model baseline (scripts/osworld_baseline.py). The ledger is a
second function next to computer_use, in the harness's XML tool-call format:

    <tool_call>
    <function=closure_ledger>
    <parameter=op>
    finish_step
    </parameter>
    <parameter=step_id>
    A2
    </parameter>
    </function>
    </tool_call>

Ledger calls never reach the VM. Their replies (and the completion gate) are shown inside the next
<tool_response>, next to the screenshot. Turns of only ledger calls, and gated finishes, are answered
in-process with the same screenshot, at most MAX_LEDGER_ONLY_TURNS per environment step, as in agent.py.

ClosureMixin works on any UIMateAgent subclass, so a closure run can reuse the baseline's exact harness;
OpenClosureAgent is the mixin on the plain UIMateAgent.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from agents.demo_workflow import OBS_SYSTEM_PROMPT
from agents.ui_mate_agent import UIMateAgent, extract_xml_tool_calls, process_image

from .closure import POLICIES, ClosureLedger, build_schedule, render_plan
from .optimizer import DEFAULT_RULE
from .planner import make_client, plan_task
from .prompts import (CLOSURE_SYSTEM_PROMPT, CLOSURE_TOOL, CLOSURE_TOOL_NAME, MAX_LEDGER_ONLY_TURNS, NOOP_COMMAND,
                      PLANNER_RETRIES)

import logging
logger = logging.getLogger("desktopenv.agent")

LEDGER_FUNCTION = {"type": "function", "function": {
    "name": CLOSURE_TOOL_NAME, "description": CLOSURE_TOOL["description"],
    "parameters": CLOSURE_TOOL["input_schema"]}}

FINISH_ACTIONS = ("finished", "call_user")  # computer_use actions that end the task
# The policy prompts and ledger replies are worded for Claude's tool protocol
FINISH_WORDING = [("reply without tool calls", "computer_use action=finished"),
                  ("[INFEASIBLE]", "infeasible (computer_use action=finished, status=failure)")]


def adapt_wording(text: str) -> str:
    for claude, harness in FINISH_WORDING:
        text = text.replace(claude, harness)
    return text


def closure_section() -> str:
    """System prompt section: the ledger function, how to call it, and the closurefirst rules."""
    return (
        "# Constraint closure ledger\n\n"
        "Besides computer_use you can call this function, in the same <tool_call> format:\n\n"
        f"<tools>\n{json.dumps(LEDGER_FUNCTION)}\n</tools>\n\n"
        "Ledger calls do not touch the screen. Put them in the same response as your computer_use calls, "
        "before them. Example:\n"
        "<tool_call>\n<function=closure_ledger>\n<parameter=op>\nstart_step\n</parameter>\n"
        "<parameter=step_id>\nA1\n</parameter>\n</function>\n</tool_call>\n"
        "The ledger's replies appear in the next <tool_response>, before the screenshot. "
        "Use true/false for passed and force_reopen, and a JSON list for affects.\n\n"
        + adapt_wording(CLOSURE_SYSTEM_PROMPT))


def _ledger_value(name: str, value: str):
    if name in ("passed", "force_reopen"):
        return value.strip().lower() in ("true", "yes", "1")
    if name == "affects":
        try:
            parsed = json.loads(value)
            return [str(c) for c in parsed] if isinstance(parsed, list) else [str(parsed)]
        except json.JSONDecodeError:
            return [c for c in re.split(r"[\s,\[\]\"']+", value) if c]
    return value.strip()


def extract_ledger_calls(response: str) -> list[dict]:
    """closure_ledger calls in a response, in order, as ClosureLedger.apply inputs."""
    calls = []
    for block in re.findall(r"<tool_call>(.*?)</tool_call>", response, re.DOTALL):
        if not re.search(rf"<function={CLOSURE_TOOL_NAME}>", block):
            continue
        calls.append({m.group(1): _ledger_value(m.group(1), m.group(2))
                      for m in re.finditer(r"<parameter=([^>]+)>\s*(.*?)\s*</parameter>", block, re.DOTALL)})
    return calls


class ClosureMixin:
    """Adds planning, the ledger function and the closure gates to a UIMateAgent (subclass)."""

    def setup_closure(self, verification_policy: str = "closurefirst", closure_rule: str = DEFAULT_RULE,
                      closure_reopen: bool = True, planner_model: Optional[str] = None,
                      planner_base_url: Optional[str] = None, planner_thinking: bool = True,
                      graph_samples: int = 1, graph_review: bool = False, max_completion_blocks: int = 2,
                      planner_provider: str = "openai", planner_effort: Optional[str] = None):
        if verification_policy not in POLICIES or verification_policy == "none":
            raise ValueError(f"OpenClosureAgent needs a verification policy, got {verification_policy!r} "
                             "(policy none is the plain baseline agent)")
        self.verification_policy = verification_policy
        self.closure_rule = closure_rule
        self.closure_reopen = closure_reopen
        self.planner_model = planner_model or self.model
        self.planner_base_url = planner_base_url or self.base_url
        self.planner_thinking = planner_thinking
        self.planner_provider = planner_provider  # "openai" (vLLM) or a Claude provider: bedrock / anthropic / vertex
        self.planner_effort = planner_effort  # Claude providers only
        self.graph_samples = graph_samples
        self.graph_review = graph_review
        self.max_completion_blocks = max_completion_blocks
        self._reset_closure()

    def _reset_closure(self):
        self.ledger: Optional[ClosureLedger] = None
        self.plan_text = ""
        self.plan_info: dict = {}
        self._plan_attempted = False
        self._completion_blocks = 0
        self._feedback: dict[int, str] = {}  # response index -> ledger text shown with the next screenshot

    def reset(self, *args, **kwargs):
        super().reset(*args, **kwargs)
        self._reset_closure()

    def _make_planner_client(self):
        if self.planner_provider != "openai":
            return make_client(self.planner_provider, effort=self.planner_effort)
        return make_client("openai", base_url=self.planner_base_url, enable_thinking=self.planner_thinking)

    def _plan(self, instruction: str, obs: Optional[dict]):
        self._plan_attempted = True
        shot = None
        if obs and obs.get("screenshot"):
            shot = {"type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{process_image(obs['screenshot'])}"}}
        client = self._make_planner_client()
        try:
            graph, info = plan_task(client, self.planner_model, instruction, shot,
                                    retries=PLANNER_RETRIES,
                                    log=lambda m: logger.warning(f"Constraint closure planning: {m}"),
                                    graph_samples=self.graph_samples, graph_review=self.graph_review)
        except Exception as e:
            logger.error(f"Constraint closure disabled for this task; planning kept failing: {e}")
            self.plan_info = {"error": str(e), "planner_usage": getattr(client, "usage", None)}
            return
        info["planner_usage"] = getattr(client, "usage", None)  # planner tokens (actor tokens: status.json)
        if not graph.constraints:
            logger.info("Planner found no constraints; running without constraint closure")
            self.plan_info = info | {"error": "no constraints"}
            return
        schedule = build_schedule(graph, self.verification_policy, self.closure_rule)
        self.ledger = ClosureLedger(graph, schedule, reopen=self.closure_reopen)
        self.plan_text = render_plan(graph, schedule)
        self.plan_info = info | {"graph": graph.to_dict(), "rule": self.closure_rule, "planner_model": self.planner_model,
                                 "planner_provider": self.planner_provider, "planner_effort": self.planner_effort,
                                 "graph_samples": self.graph_samples, "graph_review": self.graph_review}
        logger.info(f"Constraint closure plan ({self.verification_policy}):\n{self.plan_text}")
        for w in info["notes"] + schedule.warnings:
            logger.warning(f"Constraint closure: {w}")

    def build_messages(self, instruction, obs=None):
        messages = super().build_messages(instruction, obs)
        if not self._feedback:
            return messages
        total = len(self.screenshots)
        first = max(1, total - self.history_n)
        users = [m for m in messages if m["role"] == "user"]
        # User message of step s follows response s - 1 (index s - 2); the first one is the instruction
        for step, msg in zip(range(first + 1, total + 1), users[1:]):
            text = self._feedback.get(step - 2)
            if text:
                msg["content"].insert(1, {"type": "text", "text": f"[closure_ledger]\n{text}\n"})
        return messages

    def handled_without_computer_call(self, response: str) -> bool:
        # A ledger-only turn is answered below; the baseline harness must not re-ask it as a format slip
        return bool(self.ledger) and bool(extract_ledger_calls(response)) and not extract_xml_tool_calls(response)

    def predict(self, instruction: str, obs: dict):
        if not self._plan_attempted:
            self._plan(instruction, obs)
        if not self.ledger:
            return super().predict(instruction, obs)
        instruction = f"{instruction}\n\n{self.plan_text}"
        obs = {**obs, OBS_SYSTEM_PROMPT: closure_section()}

        ledger_turns = 0
        while True:
            response, codes = super().predict(instruction, obs)
            feedback = []
            for call in extract_ledger_calls(response):
                reply = adapt_wording(self.ledger.apply(call))
                logger.info(f"closure_ledger {call} -> {reply}")
                feedback.append(reply)
            computer = extract_xml_tool_calls(response)
            for call in computer:
                self.ledger.on_computer_action(call.get("action"))
            # Without a computer_use call the harness reads the turn as DONE/FAIL; a ledger-only turn
            # leaves the screen unchanged, so answer it here instead of ending the episode
            ledger_only = bool(feedback) and not computer
            again = False
            if ledger_only:
                again = ledger_turns < MAX_LEDGER_ONLY_TURNS
                if again:
                    ledger_turns += 1
                    self.ledger.metrics["ledger_only_turns"] = self.ledger.metrics.get("ledger_only_turns", 0) + 1
                else:
                    codes = [NOOP_COMMAND]  # give up and spend a no-op environment step
            # Only a real finish call is gated; a DONE the parser made from a malformed reply is a format
            # slip (re-asked by the baseline harness), and must not use up the gate's blocks
            elif (codes == ["DONE"] and any(c.get("action") in FINISH_ACTIONS for c in computer)
                  and self.ledger.completion_gate() and self._completion_blocks < self.max_completion_blocks):
                self._completion_blocks += 1
                feedback.append(adapt_wording(self.ledger.block_completion()))
                logger.info(feedback[-1])
                again = True
            if feedback:
                self._feedback[len(self.responses) - 1] = "\n".join(feedback)
            if not again:
                return response, codes

    def save_closure_report(self, result_dir: str):
        report = {"policy": self.verification_policy, "plan": self.plan_info, "plan_text": self.plan_text,
                  "agent_turns": len(self.responses)}
        if self.ledger:
            report.update(self.ledger.report())
        with open(os.path.join(result_dir, "closure.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)


class OpenClosureAgent(ClosureMixin, UIMateAgent):
    """UIMateAgent (OpenAI-compatible endpoint) with Constraint Closure Planning."""

    def __init__(self, *args, verification_policy: str = "closurefirst", closure_rule: str = DEFAULT_RULE,
                 closure_reopen: bool = True, planner_model: Optional[str] = None,
                 planner_base_url: Optional[str] = None, planner_thinking: bool = True, graph_samples: int = 1,
                 graph_review: bool = False, max_completion_blocks: int = 2, **kwargs):
        super().__init__(*args, **kwargs)
        self.setup_closure(verification_policy, closure_rule, closure_reopen, planner_model,
                           planner_base_url, planner_thinking, graph_samples, graph_review, max_completion_blocks)
