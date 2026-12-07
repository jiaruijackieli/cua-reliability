"""Ground-truth execution simulator for comparing verification policies (none vs closurefirst).

The world uses the TRUE dependency graph; the agent plans and decides what to verify with a BELIEVED
graph (the LLM's, possibly wrong). Per episode:
  * executing action a may break each constraint it truly affects (prob p_err); a break persists until
    repaired - later correct actions do not undo it
  * verifying c detects a real violation with prob 1 - p_miss (no false alarms). With miss_corr > 0,
    repeated checks of the same violation are correlated: each later check reuses the first check's
    outcome with prob miss_corr (an LLM verifier tends to repeat its own mistake), else draws afresh.
    The per-check miss rate stays p_miss; only the benefit of checking again shrinks
  * on detection the agent repairs: redo the culprit action and every already-executed action
    downstream of it (they consumed the broken state); redone actions can break things again and,
    through the believed graph, reopen verified constraints
  * dynamic replanning: after a planned action, with prob p_replan the agent inserts an unplanned action
    that can change one random constraint (e.g. "change quantity" -> budget)
  * irreversible actions run with a required constraint violated fail that constraint permanently

closurefirst triggers verification dynamically with the same rules as ClosureLedger: it verifies a
constraint as soon as no queued action the agent believes can change it remains. Two hybrid knobs:
  * closure_checks = n   check n times at the closure point (stop at the first detection)
  * progress_every = k   while c is still open, run a progress check after every k-th believed writer
                         of c; it catches violations of the work done so far but does not verify c
"""
from __future__ import annotations

import random
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Optional

from ..closure import POLICIES, build_schedule
from ..graph import COMMIT, Action, TaskGraph, build_precedence
from ..optimizer import DEFAULT_RULE


@dataclass
class SimConfig:
    p_err: float = 0.08
    p_miss: float = 0.1
    p_replan: float = 0.05
    reopen: bool = True
    budget_factor: float = 4.0
    miss_corr: float = 0.0  # correlation of repeated verifier misses on one violation (0 = independent)
    closure_checks: int = 1  # closurefirst: checks at the closure point
    progress_every: int = 0  # closurefirst: progress check every k believed writers of an open constraint


@dataclass
class Episode:
    policy: str
    success: bool
    constraint_satisfaction: float
    verifications: int
    passed_verifications: int
    stale_verifications: int
    violations: int
    detected: int
    final_violations: int  # constraints violated at the end or when an irreversible action ran
    detection_delays: list[int]
    recovery_actions: int
    actions: int
    planned_actions: int
    replans: int
    reopened: int
    commit_blocks: int
    objective: float
    planner_objective: float
    finished: bool = True
    progress_checks: int = 0

    @property
    def stale_rate(self) -> Optional[float]:
        return self.stale_verifications / self.passed_verifications if self.passed_verifications else None

    @property
    def mean_delay(self) -> Optional[float]:
        return sum(self.detection_delays) / len(self.detection_delays) if self.detection_delays else None

    def row(self) -> dict:
        d = asdict(self)
        d.pop("detection_delays")
        d["stale_rate"] = self.stale_rate
        d["mean_delay"] = self.mean_delay
        return d


def simulate(true_graph: TaskGraph, believed: TaskGraph, policy: str, cfg: SimConfig, rng: random.Random,
             rule: str = DEFAULT_RULE, schedule=None) -> Episode:
    spec = POLICIES[policy]
    sched = schedule or build_schedule(believed, policy, rule)
    cids = true_graph.constraint_ids()
    kind = {a.id: a.kind for a in true_graph.actions}
    true_aff = {a.id: set(a.affects) for a in true_graph.actions}
    bel_aff = {a.id: set(a.affects) for a in believed.actions}
    succ: dict[str, set[str]] = {a: set() for a in kind}
    for a, ps in build_precedence(true_graph).preds.items():
        for p in ps:
            succ[p].add(a)
    true_gates = {a: [c.id for c in true_graph.constraints if a in c.required_for] for a in kind}
    bel_gates = {a: [c for c, ks in sched.required_for.items() if a in ks] for a in kind}

    queue: deque[str] = deque(sched.order)
    executed: list[str] = []
    executed_set: set[str] = set()
    pending_fix: dict[str, set[str]] = {}
    violated: dict[str, Optional[int]] = {c: None for c in cids}
    culprit: dict[str, Optional[str]] = {c: None for c in cids}
    unrecoverable: set[str] = set()
    verified = {c: False for c in cids}
    live: set[str] = set()  # constraints whose last passed verification is still valid in the true world
    committed_bad: set[str] = set()
    first_miss: dict[tuple[str, int], bool] = {}  # (constraint, violation start) -> first check missed it
    since_check = {c: 0 for c in cids}  # believed writers of c finished since its last check
    m = dict(verifications=0, passed=0, stale=0, violations=0, detected=0, recovery=0, actions=0, replans=0,
             reopened=0, commit_blocks=0, progress=0)
    delays: list[int] = []
    budget = int(cfg.budget_factor * len(sched.order)) + 10
    n_extra = 0

    def awaiting(c: str) -> bool:
        return any(c in pending_fix.get(a, ()) for a in queue)

    def remaining(c: str) -> int:
        return sum(1 for a in queue if c in bel_aff[a])

    def repair(c: str):
        a0 = culprit[c]
        if a0 is None or kind[a0] == COMMIT:
            unrecoverable.add(c)  # cannot redo an irreversible action
            return
        if a0 in queue:
            pending_fix.setdefault(a0, set()).add(c)
            return
        down, stack = set(), list(succ.get(a0, ()))
        while stack:
            x = stack.pop()
            if x not in down:
                down.add(x)
                stack.extend(succ.get(x, ()))
        redo = [a0] + [a for a in dict.fromkeys(executed) if a in down and kind[a] != COMMIT and a not in queue]
        for a in reversed(redo):
            queue.appendleft(a)
        pending_fix.setdefault(a0, set()).add(c)
        m["recovery"] += len(redo)

    def missed(c: str) -> bool:
        key = (c, violated[c])
        if cfg.miss_corr > 0 and key in first_miss and rng.random() < cfg.miss_corr:
            return first_miss[key]
        miss = rng.random() < cfg.p_miss
        first_miss.setdefault(key, miss)
        return miss

    def detect(c: str):
        m["detected"] += 1
        delays.append(m["actions"] - violated[c])
        verified[c] = False
        live.discard(c)
        repair(c)

    def verify(c: str) -> bool:
        if c in unrecoverable:
            return False
        m["verifications"] += 1
        since_check[c] = 0
        if violated[c] is not None and not missed(c):
            detect(c)
            return False
        verified[c] = True
        live.add(c)
        m["passed"] += 1
        return True

    def verify_closed(c: str) -> bool:
        for _ in range(max(1, cfg.closure_checks)):
            if not verify(c):
                return False
        return True

    def progress_check(c: str):
        """Check the work on an open constraint so far; a pass does not verify it."""
        m["verifications"] += 1
        m["progress"] += 1
        since_check[c] = 0
        if violated[c] is not None and not missed(c):
            detect(c)

    def execute(a: str):
        m["actions"] += 1
        t = m["actions"]
        if kind[a] == COMMIT:
            committed_bad.update(c for c in true_gates[a] if violated[c] is not None)
        fixes = pending_fix.pop(a, set())
        for c in sorted(true_aff[a]):
            if c in live:
                m["stale"] += 1
                live.discard(c)
            if c in fixes and violated[c] is not None:
                violated[c], culprit[c] = None, None
            if violated[c] is None and rng.random() < cfg.p_err:
                violated[c], culprit[c] = t, a
                m["violations"] += 1
        for c in bel_aff[a]:
            if verified[c] and (cfg.reopen or not spec.closure_aware):
                verified[c] = False
                m["reopened"] += 1
        executed.append(a)
        executed_set.add(a)

    def after(a: str):
        if spec.verify == "closure":
            for c in cids:
                if not verified[c] and not awaiting(c) and remaining(c) == 0 and c not in unrecoverable:
                    verify_closed(c)
            if cfg.progress_every:
                for c in sorted(bel_aff[a]):
                    since_check[c] += 1
                    if (since_check[c] >= cfg.progress_every and not verified[c] and remaining(c) > 0
                            and not awaiting(c) and c not in unrecoverable):
                        progress_check(c)

    while m["actions"] < budget:
        if not queue:
            if spec.completion_gate:
                for c in cids:
                    if not verified[c] and not awaiting(c) and c not in unrecoverable:
                        verify_closed(c)
                if queue:
                    continue
            break
        a = queue[0]
        if kind[a] == COMMIT and spec.gate_commits:
            unver = [c for c in bel_gates[a] if not verified[c] and c not in unrecoverable]
            if unver:
                m["commit_blocks"] += 1
                for c in unver:
                    if not awaiting(c):
                        verify_closed(c)
                if queue[0] != a:
                    continue
        queue.popleft()
        planned = a in sched.order and a not in executed_set
        execute(a)
        if planned and kind[a] != COMMIT and rng.random() < cfg.p_replan and cids:
            n_extra += 1
            x = f"X{n_extra}"
            c = rng.choice(cids)
            kind[x], true_aff[x], bel_aff[x], succ[x] = "edit", {c}, {c}, set()
            true_gates[x], bel_gates[x] = [], []
            queue.appendleft(x)
            m["replans"] += 1
        after(a)

    finished = not queue
    bad = {c for c in cids if violated[c] is not None} | committed_bad
    return Episode(
        policy=policy, success=finished and not bad, constraint_satisfaction=1 - len(bad) / len(cids) if cids else 1.0,
        verifications=m["verifications"], passed_verifications=m["passed"], stale_verifications=m["stale"],
        violations=m["violations"], detected=m["detected"],
        final_violations=len(bad),
        detection_delays=delays, recovery_actions=m["recovery"], actions=m["actions"],
        planned_actions=len(sched.order), replans=m["replans"], reopened=m["reopened"],
        commit_blocks=m["commit_blocks"], objective=sched.objective, planner_objective=sched.planner_objective,
        finished=finished, progress_checks=m["progress"],
    )
