"""Action–constraint dependency graph and the constraint closure objective.

A task is a set of constraints C and a planned list of actions A. Two graphs connect them:
  * the action prerequisite graph   a.requires  (a may only run after these actions)
  * the action–constraint graph     a.affects   (D(a, c) = 1: running a can change whether c holds)

For an action ordering P, the closure point of c is the position of the last action that can
change it, K_c(P) = max{pos_P(a) : D(a, c) = 1} (0 if nothing can). After K_c the constraint is
stable, so it can be verified once and the verification stays valid. Closure optimization picks the
legal ordering minimizing sum_c w_c * K_c(P).
"""
from __future__ import annotations

import copy
import random
from dataclasses import asdict, dataclass, field
from heapq import heapify, heappop, heappush
from typing import Iterable, Optional

EDIT, NAVIGATE, READ, COMMIT, VERIFY = "edit", "navigate", "read", "commit", "verify"
STEP_KINDS = (EDIT, NAVIGATE, READ, COMMIT, VERIFY)
READ_ONLY_KINDS = (READ, VERIFY)


@dataclass
class Constraint:
    id: str
    description: str = ""
    weight: float = 1.0  # w_c: importance
    check: str = ""  # how to verify it on screen
    required_for: list[str] = field(default_factory=list)  # irreversible actions gated on it


@dataclass
class Action:
    id: str
    description: str = ""
    kind: str = EDIT  # commit = irreversible / finalizing
    requires: list[str] = field(default_factory=list)  # prerequisite action ids
    affects: list[str] = field(default_factory=list)  # constraint ids c with D(a, c) = 1
    verifies: Optional[str] = None  # constraint id, VERIFY steps only


@dataclass
class TaskGraph:
    constraints: list[Constraint]
    actions: list[Action]  # planner order
    task: str = ""

    def constraint_ids(self) -> list[str]:
        return [c.id for c in self.constraints]

    def action_ids(self) -> list[str]:
        return [a.id for a in self.actions]

    def by_id(self) -> dict[str, Action]:
        return {a.id: a for a in self.actions}

    def weights(self) -> dict[str, float]:
        return {c.id: c.weight for c in self.constraints}

    def writers(self, order: Optional[Iterable[str]] = None) -> dict[str, list[str]]:
        """Constraint id -> ids of actions that can change it, in `order` (default: planner order)."""
        by_id = self.by_id()
        ids = list(order) if order is not None else self.action_ids()
        out = {c.id: [] for c in self.constraints}
        for aid in ids:
            for c in by_id[aid].affects:
                if c in out:
                    out[c].append(aid)
        return out

    def edges(self) -> set[tuple[str, str]]:
        """D as a set of (action, constraint) pairs."""
        cids = set(self.constraint_ids())
        return {(a.id, c) for a in self.actions for c in a.affects if c in cids}

    def prereq_edges(self) -> set[tuple[str, str]]:
        return {(p, a.id) for a in self.actions for p in a.requires}

    def copy(self) -> "TaskGraph":
        return copy.deepcopy(self)

    def to_dict(self) -> dict:
        return {"task": self.task, "constraints": [asdict(c) for c in self.constraints],
                "actions": [asdict(a) for a in self.actions]}

    @classmethod
    def from_dict(cls, d: dict) -> "TaskGraph":
        return cls(constraints=[Constraint(**c) for c in d["constraints"]],
                   actions=[Action(**a) for a in d["actions"]], task=d.get("task", ""))


# prerequisite graph

def _ancestors(node: str, preds: dict[str, set[str]]) -> set[str]:
    seen, stack = set(), list(preds[node])
    while stack:
        n = stack.pop()
        if n not in seen:
            seen.add(n)
            stack.extend(preds[n])
    return seen


def ancestors(node: str, preds: dict[str, set[str]]) -> set[str]:
    return _ancestors(node, preds)


def stable_topo(ids: list[str], preds: dict[str, set[str]]) -> Optional[list[str]]:
    """Topological order that stays as close to `ids` order as possible; None on a cycle."""
    idx = {a: i for i, a in enumerate(ids)}
    succ: dict[str, list[str]] = {a: [] for a in ids}
    indeg = {a: 0 for a in ids}
    for a in ids:
        for p in preds[a]:
            if p in idx:
                succ[p].append(a)
                indeg[a] += 1
    heap = [(idx[a], a) for a in ids if indeg[a] == 0]
    heapify(heap)
    out = []
    while heap:
        _, a = heappop(heap)
        out.append(a)
        for s in succ[a]:
            indeg[s] -= 1
            if indeg[s] == 0:
                heappush(heap, (idx[s], s))
    return out if len(out) == len(ids) else None


@dataclass
class Precedence:
    preds: dict[str, set[str]]  # action -> actions that must come before it
    required_for: dict[str, list[str]]  # constraint -> commits gated on it (only satisfiable gates)
    warnings: list[str]


def build_precedence(graph: TaskGraph) -> Precedence:
    """Prerequisite edges plus commit gates: every action that can change a constraint an irreversible
    action requires must run before that action. Unknown ids, cycles and gates that can never be met
    are dropped with a warning."""
    warnings: list[str] = []
    ids = graph.action_ids()
    by_id = graph.by_id()
    pos = {a: i for i, a in enumerate(ids)}
    preds: dict[str, set[str]] = {a: set() for a in ids}
    for a in graph.actions:
        for p in a.requires:
            if p not in pos:
                warnings.append(f"{a.id} requires unknown action {p}; ignored")
            elif p != a.id:
                preds[a.id].add(p)

    # Break prerequisite cycles; every cycle has an edge pointing backwards in planner order
    while stable_topo(ids, preds) is None:
        p, a = next((p, a) for a in ids for p in sorted(preds[a], key=pos.get)
                    if pos[p] > pos[a] and a in _ancestors(p, preds))
        preds[a].discard(p)
        warnings.append(f"prerequisite cycle: dropped {p} -> {a}")

    writers = graph.writers()
    required: dict[str, list[str]] = {}
    for c in graph.constraints:
        required[c.id] = []
        for k in c.required_for:
            if k not in by_id or by_id[k].kind != COMMIT:
                warnings.append(f"{c.id}: gate on {k} dropped (not an irreversible action)")
            elif c.id in by_id[k].affects:
                warnings.append(f"{c.id}: gate on {k} dropped ({k} itself changes it; verified after it)")
            elif any(w != k and k in _ancestors(w, preds) for w in writers[c.id]):
                late = next(w for w in writers[c.id] if w != k and k in _ancestors(w, preds))
                warnings.append(f"{c.id}: gate on {k} dropped ({late} can change it but must come after {k})")
            else:
                required[c.id].append(k)
                for w in writers[c.id]:
                    preds[k].add(w)
    return Precedence(preds=preds, required_for=required, warnings=warnings)


def is_valid_order(order: list[str], preds: dict[str, set[str]]) -> bool:
    seen: set[str] = set()
    for a in order:
        if not preds.get(a, set()) <= seen:
            return False
        seen.add(a)
    return len(seen) == len(preds)


# closure objective

def closure_points(order: list[str], graph: TaskGraph) -> dict[str, int]:
    """K_c(P): 1-based position of the last action in `order` that can change c (0 if none)."""
    by_id = graph.by_id()
    K = {c.id: 0 for c in graph.constraints}
    for i, aid in enumerate(order, 1):
        for c in by_id[aid].affects:
            if c in K:
                K[c] = i
    return K


def closure_objective(order: list[str], graph: TaskGraph) -> float:
    """sum_c w_c * K_c(P)."""
    K = closure_points(order, graph)
    return sum(c.weight * K[c.id] for c in graph.constraints)


# dependency-graph noise (robustness ablation)

def perturb(graph: TaskGraph, miss: float, spurious: float, rng: random.Random) -> TaskGraph:
    """Copy of `graph` whose D has each true edge dropped with prob `miss` and each non-edge added with
    prob `spurious` (irreversible actions excluded), mimicking a wrong LLM dependency graph."""
    g = graph.copy()
    cids = g.constraint_ids()
    for a in g.actions:
        kept = [c for c in a.affects if rng.random() >= miss]
        if a.kind != COMMIT:
            kept += [c for c in cids if c not in a.affects and rng.random() < spurious]
        a.affects = [c for c in cids if c in kept]
    return g
