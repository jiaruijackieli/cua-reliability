"""Claude computer-use agent with Constraint Closure planning.

Before the first action it runs the two LLM stages (planner -> constraints + actions; dependency graph
generator -> prerequisites + D(a, c)), orders the actions with the chosen policy (ClosureFirst by
default), schedules VERIFY steps, and then drives execution through a `closure_ledger` tool offered
next to the computer tool. Under closure policies the ledger rejects premature verification, refuses
steps that would reopen a verified constraint unless forced (and reopens it when forced), blocks
irreversible actions whose constraints are unverified, and blocks task completion until every
constraint is verified. Policy none is the plain AnthropicAgent.
"""
from __future__ import annotations

import io
import json
import os
from typing import Optional

from PIL import Image

from mm_agents.anthropic.main import AnthropicAgent
from mm_agents.anthropic.utils import get_model_name

from .closure import POLICIES, ClosureLedger, build_schedule, render_plan
from .optimizer import DEFAULT_RULE
from .planner import make_client, plan_task
from .prompts import (CLOSURE_SYSTEM_PROMPT, CLOSURE_TOOL, CLOSURE_TOOL_NAME, MAX_LEDGER_ONLY_TURNS, NOOP_COMMAND,
                      PLANNER_RETRIES)

import logging
logger = logging.getLogger("desktopenv.agent")


class ConstraintClosureAgent(AnthropicAgent):
    def __init__(self, *args, max_completion_blocks: int = 2, verification_policy: str = "closurefirst",
                 closure_rule: str = DEFAULT_RULE, closure_reopen: bool = True,
                 graph_model: Optional[str] = None, graph_samples: int = 1, graph_review: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        if verification_policy not in POLICIES or verification_policy == "none":
            raise ValueError(f"verification_policy must be one of {[p for p in POLICIES if p != 'none']} "
                             f"(use AnthropicAgent for no verification)")
        self.max_completion_blocks = max_completion_blocks
        self.verification_policy = verification_policy
        self.closure_rule = closure_rule
        self.closure_reopen = closure_reopen
        self.graph_model = graph_model
        self.graph_samples = graph_samples
        self.graph_review = graph_review
        self._base_system_prompt_suffix = self.system_prompt_suffix
        self._reset_closure()

    def _reset_closure(self):
        self.ledger: Optional[ClosureLedger] = None
        self.plan_text: Optional[str] = None
        self.plan_info: dict = {}
        self._plan_attempted = False
        self._ledger_replies: dict[str, str] = {}
        self._completion_blocks = 0
        self.system_prompt_suffix = self._base_system_prompt_suffix

    def reset(self, _logger=None, *args, **kwargs):
        global logger
        logger = _logger or logging.getLogger("desktopenv.agent")
        super().reset(_logger, *args, **kwargs)
        self._reset_closure()

    # planning: LLM planner + dependency graph generator + optimizer + scheduler
    def _make_client(self):
        return make_client(self.provider.value, self.api_key)

    def _screenshot_block(self, png: bytes) -> dict:
        img = Image.open(io.BytesIO(png)).resize((self.api_width, self.api_height), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return self._make_image_block(buf.getvalue())

    def _plan(self, instruction: str, obs: Optional[dict]):
        self._plan_attempted = True
        shot = self._screenshot_block(obs["screenshot"]) if obs and obs.get("screenshot") else None
        model_id = get_model_name(self.provider, self.graph_model or self.model_name)
        try:
            graph, info = plan_task(self._make_client(), model_id, instruction, shot, retries=PLANNER_RETRIES,
                                    log=lambda m: logger.warning(f"Constraint closure planning: {m}"),
                                    graph_samples=self.graph_samples, graph_review=self.graph_review)
        except Exception as e:
            logger.error(f"Constraint closure disabled for this task; planning kept failing: {e}")
            self.plan_info = {"error": str(e)}
            return
        if not graph.constraints:
            logger.info("Planner found no constraints; running without constraint closure")
            self.plan_info = info | {"error": "no constraints"}
            return
        schedule = build_schedule(graph, self.verification_policy, self.closure_rule)
        self.ledger = ClosureLedger(graph, schedule, reopen=self.closure_reopen)
        self.plan_text = render_plan(graph, schedule)
        self.system_prompt_suffix = (self._base_system_prompt_suffix + "\n\n"
                                     + CLOSURE_SYSTEM_PROMPT).strip()
        self.plan_info = info | {"graph": graph.to_dict(), "rule": self.closure_rule,
                                 "graph_samples": self.graph_samples, "graph_review": self.graph_review}
        logger.info(f"Constraint closure plan ({self.verification_policy}):\n{self.plan_text}")
        for w in info["notes"] + schedule.warnings:
            logger.warning(f"Constraint closure: {w}")

    def _extra_tools(self) -> list:
        return [CLOSURE_TOOL] if self.ledger else []

    # execution: ledger tool calls, invalidation tracking, gating
    def parse_actions_from_tool_call(self, tool_call):
        if tool_call.get("name") == CLOSURE_TOOL_NAME:
            tid = tool_call.get("id")
            if tid not in self._ledger_replies:
                reply = self.ledger.apply(tool_call.get("input") or {}) if self.ledger else "Ledger inactive."
                self._ledger_replies[tid] = reply
                logger.info(f"closure_ledger {tool_call.get('input')} -> {reply}")
            return NOOP_COMMAND
        command = super().parse_actions_from_tool_call(tool_call)
        if self.ledger:
            self.ledger.on_computer_action((tool_call.get("input") or {}).get("action"))
        return command

    def add_tool_result(self, tool_call_id, result, screenshot=None, extra_screenshots=None):
        result = self._ledger_replies.pop(tool_call_id, result)
        super().add_tool_result(tool_call_id, result, screenshot=screenshot, extra_screenshots=extra_screenshots)

    def predict(self, task_instruction: str, obs: dict = None, system=None):
        if not self.messages and not self._plan_attempted:
            self._plan(task_instruction, obs)
        if self.plan_text:
            task_instruction = f"{task_instruction}\n\n{self.plan_text}"

        reasonings, actions = super().predict(task_instruction, dict(obs) if obs else obs)

        ledger_turns = 0
        while self.ledger and actions:
            # Completion gate: a reply without tool calls means "done"; refuse while constraints are unverified
            if (actions[0].get("action_type") == "DONE" and self.ledger.completion_gate()
                    and self._completion_blocks < self.max_completion_blocks):
                self._completion_blocks += 1
                gate = self.ledger.block_completion()
                logger.info(gate)
                self.messages.append({"role": "user", "content": [{"type": "text", "text": gate}]})
            # A turn of only ledger calls leaves the screen unchanged: answer it here, with the same
            # screenshot, instead of spending an environment step (and a VM round trip) on a no-op
            elif (actions[0].get("action_type") not in ("DONE", "FAIL") and ledger_turns < MAX_LEDGER_ONLY_TURNS
                  and all(a.get("name") == CLOSURE_TOOL_NAME for a in actions)):
                ledger_turns += 1
                self.ledger.metrics["ledger_only_turns"] = self.ledger.metrics.get("ledger_only_turns", 0) + 1
            else:
                break
            self.current_step -= 1  # the re-ask is part of the same step
            reasonings, actions = super().predict(task_instruction, dict(obs) if obs else obs)

        # Ledger calls never reach the VM; keep a no-op only when the turn had nothing else
        if actions and actions[0].get("action_type") not in ("DONE", "FAIL"):
            computer = [a for a in actions if a.get("name") != CLOSURE_TOOL_NAME]
            actions = computer or [dict(actions[-1], command=NOOP_COMMAND)]
        return reasonings, actions

    def save_closure_report(self, result_dir: str):
        report = {"policy": self.verification_policy, "plan": self.plan_info, "plan_text": self.plan_text}
        if self.ledger:
            report.update(self.ledger.report())
        with open(os.path.join(result_dir, "closure.json"), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
