"""PointerAgent for the OSWorld harness (lib_run_single.run_single_example): upstream main.py's orchestrator.

planning="pointer" is the Pointer arm (upstream milestone planner); planning="closurefirst" swaps in
ClosurePlanner (constraint closure graph + ClosureFirst schedule as milestones) and changes nothing else.

First predict(): feasibility gate (Claude) -> FAIL if infeasible, else planner (Claude) -> milestones.
Every predict(): the open-model executor works until it emits one GUI action (returned as pyautogui code),
`done` (DONE) or `fail` (FAIL); an exhausted inner budget returns WAIT. As in upstream's reported runs the
verifier is off. Deviation: upstream maps done/fail to DONE/FAIL one predict() later, through a WAIT
"verifying" sentinel; here they are returned at once, so that no-op step does not use the 50-step budget.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Optional

from agents.ui_mate_agent import process_image
from pointer.knowledge import KnowledgeBank
from pointer.types import AgentState, ExecutorAction, ExecutorDecision, Phase

from .claude_agents import CLAUDE_MODEL, FeasibilityGate, Planner
from .closure_planner import ClosurePlanner
from .executor import OpenExecutor
from .vm import VMHandle

logger = logging.getLogger("desktopenv.agent")

PLANNING = ("pointer", "closurefirst")


class PointerAgent:
    def __init__(self, model: str, base_url: str, claude_model: str = CLAUDE_MODEL, gate_effort: str = "high",
                 planner_effort: str = "max", use_gate: bool = True, planning: str = "pointer",
                 closure_options: Optional[dict] = None, plan_view: Optional[str] = None, **executor_kwargs):
        if planning not in PLANNING:
            raise ValueError(f"planning must be one of {PLANNING}, got {planning!r}")
        self.claude_model, self.gate_effort, self.planner_effort = claude_model, gate_effort, planner_effort
        self.planning = planning
        self.closure_options = closure_options or {}  # ClosurePlanner: graph_samples, graph_review, rule
        self.use_gate = use_gate
        # what the executor sees of the plan: closurefirst shows only the current milestone (+ case file), 11-26
        self.plan_view = plan_view or ("current" if planning == "closurefirst" else "full")
        self.executor = OpenExecutor(model, base_url, plan_view=self.plan_view, **executor_kwargs)
        self.logger = logger
        self.reset()

    def reset(self, _logger: Optional[logging.Logger] = None, vm_ip: Optional[str] = None, **kwargs):
        self.logger = _logger or logger
        self.env = VMHandle(vm_ip) if vm_ip else None
        self.state = AgentState()
        self.executor.reset()
        self.executor.env = self.env
        self.inference_stats = self.executor.stats  # executor LLM calls, saved in status.json
        self.gate: Optional[FeasibilityGate] = None
        self.planner = None  # Planner or ClosurePlanner
        self.report: dict = {"planning": self.planning, "plan_view": self.plan_view, "gate": None, "plan": None, "decision": None,
                             "phase_seconds": {}}

    def _start(self, instruction: str, screenshot: bytes):
        knowledge = KnowledgeBank()
        start = time.monotonic()
        knowledge.get_app_versions(self.env)
        self.report["phase_seconds"]["knowledge"] = time.monotonic() - start
        if self.use_gate:
            start = time.monotonic()
            self.gate = FeasibilityGate(self.env, knowledge, self.claude_model, self.gate_effort)
            verdict = self.gate.run(instruction, screenshot)
            self.report["phase_seconds"]["gate"] = time.monotonic() - start
            self.report["gate"] = {"infeasible": verdict.infeasible, "reason": verdict.reason}
            self.logger.info(f"=== GATE: {'INFEASIBLE' if verdict.infeasible else 'FEASIBLE'} ===\n{verdict.reason}")
            if verdict.infeasible:
                self.state.phase = Phase.FAILED
                return
        start = time.monotonic()
        if self.planning == "closurefirst":
            self.planner = ClosurePlanner(knowledge, self.claude_model, self.planner_effort, **self.closure_options)
        else:
            self.planner = Planner(knowledge, self.claude_model, self.planner_effort)
        self.state.plan = self.planner.run(instruction, screenshot)
        self.report["phase_seconds"]["planner"] = time.monotonic() - start
        self.report["plan"] = self.state.plan.to_dict()
        self.logger.info(f"=== PLAN ===\n{self.state.plan.format()}")
        self.state.phase = Phase.EXECUTING

    def predict(self, instruction: str, obs: dict):
        self.state.step_count += 1
        if self.state.phase == Phase.FEASIBILITY_CHECK:
            self._start(instruction, obs["screenshot"])
        if self.state.phase == Phase.FAILED:
            self.report["decision"] = self.report["decision"] or {"by": "gate", "action": "FAIL"}
            return "Task infeasible (feasibility gate).", ["FAIL"]
        action, self.state = self.executor.run(instruction, self.state, process_image(obs["screenshot"]))
        response = self.executor.last_response
        if action is None:
            self.logger.info("=== EXECUTION: LOOP LIMIT ===")
            return response, ["WAIT"]
        if isinstance(action, ExecutorAction):
            code = "DONE" if action.decision == ExecutorDecision.DONE else "FAIL"
            self.state.phase = Phase.DONE if code == "DONE" else Phase.FAILED
            self.report["decision"] = {"by": "executor", "action": code, "reason": action.reason}
            self.logger.info(f"=== EXECUTION: {code} ===\n{action.reason}")
            return response, [code]
        return response, [action]

    # lib_run_single calls this hook (named for the closure agents) after evaluation
    def save_closure_report(self, result_dir: str):
        ex = self.executor
        self.report.update({
            "claude_model": self.claude_model, "gate_effort": self.gate_effort, "planner_effort": self.planner_effort,
            "final_plan": self.state.plan.to_dict() if self.state.plan else None,
            "steps": self.state.step_count, "executor_calls": len(ex.stats),
            "tool_counts": dict(ex.tool_counts), "unknown_tools": ex.unknown_tools, "compactions": ex.compactions,
            "gate_usage": self.gate.llm.usage_totals() if self.gate else None,
            "gate_transcript": self.gate.llm.transcript if self.gate else None,
            "planner_usage": self.planner.usage_totals() if self.planner else None,
        })
        if isinstance(self.planner, ClosurePlanner):
            self.report["closure_plan"] = self.planner.info
        with open(os.path.join(result_dir, "pointer.json"), "w", encoding="utf-8") as f:
            json.dump(self.report, f, indent=2, default=str)
