"""Constraint Closure Planning: stability-aware verification for long-horizon computer-use agents.

Two agents share the planner, optimizer and ledger: OpenClosureAgent (open models on an OpenAI-compatible
endpoint, UI-Mate harness; needs research/vendor on sys.path) and ConstraintClosureAgent (Claude, OSWorld's
AnthropicAgent). Both are imported lazily, so neither backend is needed for the other or for the core.
"""

from .closure import POLICIES, ClosureLedger, Schedule, build_schedule, render_plan
from .graph import Action, Constraint, TaskGraph, build_precedence, closure_objective, closure_points
from .optimizer import RULES, closure_first, optimal_order, planner_order

__all__ = ["OpenClosureAgent", "ConstraintClosureAgent", "POLICIES", "ClosureLedger", "Schedule", "build_schedule",
           "render_plan", "Action", "Constraint", "TaskGraph", "build_precedence", "closure_objective",
           "closure_points", "RULES", "closure_first", "optimal_order", "planner_order"]


def __getattr__(name):
    if name == "OpenClosureAgent":
        from .open_agent import OpenClosureAgent
        return OpenClosureAgent
    if name == "ConstraintClosureAgent":
        from .agent import ConstraintClosureAgent
        return ConstraintClosureAgent
    raise AttributeError(name)
