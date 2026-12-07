"""Verification policies, schedules and the runtime closure ledger.

Pipeline (planner.py does the LLM parts 1-2):
  1. LLM planner                task -> constraints (weighted) + actions
  2. LLM dependency generator   -> prerequisite graph + action–constraint graph D
  3. Optimizer                  legal action order (planner / ClosureFirst)             optimizer.py
  4. Scheduler                  VERIFY steps placed by the verification policy           build_schedule
  5. Ledger                     runtime closure tracking: R_c, verify, reopen, gates     ClosureLedger

Policies:
  none            no verification
  closurefirst    ClosureFirst reorders actions so constraints close early; verify at closure
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional

from .graph import (COMMIT, EDIT, READ_ONLY_KINDS, STEP_KINDS, VERIFY, Action, Constraint, TaskGraph,
                    build_precedence, closure_objective, closure_points)
from .optimizer import DEFAULT_RULE, order_actions
from .optimizer import unrelated_in_place as unrelated_in_place_order

# Computer-tool actions that can change application state; everything else only observes.
MUTATING_ACTIONS = {
    "left_click", "right_click", "double_click", "triple_click", "middle_click", "left_press",
    "left_click_drag", "left_mouse_down", "left_mouse_up", "type", "key", "hold_key",
    "drag", "hotkey", "press", "key_down",  # UI-Mate harness (open models)
}


@dataclass(frozen=True)
class PolicySpec:
    ordering: str  # planner | closurefirst
    verify: str  # none | closure
    closure_aware: bool  # reject verification while writers are pending; refuse unforced reopening
    gate_commits: bool  # irreversible actions need their constraints VERIFIED
    completion_gate: bool  # task completion needs every constraint VERIFIED


POLICIES: dict[str, PolicySpec] = {
    "none": PolicySpec("planner", "none", False, False, False),
    "closurefirst": PolicySpec("closurefirst", "closure", True, True, True),
}
CLOSURE_POLICIES = ("closurefirst",)


def verify_step_id(constraint_id: str) -> str:
    return f"V:{constraint_id}"


@dataclass
class Schedule:
    policy: str
    steps: list[Action]  # execution order, VERIFY steps included
    order: list[str]  # action order (no VERIFY steps)
    planner_order: list[str]
    closure_point: dict[str, Optional[str]]  # constraint -> last action that can change it (None: nothing can)
    required_for: dict[str, list[str]]  # constraint -> irreversible actions gated on it
    objective: float  # sum_c w_c K_c of `order`
    planner_objective: float
    warnings: list[str] = field(default_factory=list)


def build_schedule(graph: TaskGraph, policy: str = "closurefirst", rule: str = DEFAULT_RULE,
                   unrelated_in_place: bool = False) -> Schedule:
    """unrelated_in_place: actions that change no constraint keep their planner position instead of going last
    (optimizer.unrelated_in_place); closure points and so VERIFY placement are the same either way."""
    spec = POLICIES[policy]
    prec = build_precedence(graph)
    warnings = list(prec.warnings)
    order = order_actions(graph, prec.preds, spec.ordering, rule)
    if unrelated_in_place and spec.ordering != "planner":
        order = unrelated_in_place_order(order, graph, prec.preds)
    planner = order_actions(graph, prec.preds, "planner")
    by_id = graph.by_id()
    cons = {c.id: c for c in graph.constraints}
    K = closure_points(order, graph)
    closure_point = {c: (order[k - 1] if k else None) for c, k in K.items()}
    required = prec.required_for if spec.gate_commits else {c: [] for c in cons}

    def vstep(cid: str, after: Optional[str]) -> Action:
        c = cons[cid]
        return Action(id=verify_step_id(cid), kind=VERIFY, verifies=cid, requires=[after] if after else [],
                      description=f"Verify {cid}: {c.description}" + (f" ({c.check})" if c.check else ""))

    inserts: dict[int, list[Action]] = {}  # VERIFY steps inserted before order[i]
    if spec.verify == "closure":
        pos = {a: i for i, a in enumerate(order)}
        for cid in cons:
            w = closure_point[cid]
            if w is not None:
                at = pos[w] + 1
            else:
                # Nothing can change it: check before the first irreversible action that needs it, else at the end
                gated = [pos[k] for k in required[cid]]
                at = min(gated) if gated else len(order)
            inserts.setdefault(at, []).append(vstep(cid, w))
    steps: list[Action] = []
    for i in range(len(order) + 1):
        steps.extend(inserts.get(i, []))
        if i < len(order):
            steps.append(by_id[order[i]])
    return Schedule(policy=policy, steps=steps, order=order, planner_order=planner, closure_point=closure_point,
                    required_for=required, objective=closure_objective(order, graph),
                    planner_objective=closure_objective(planner, graph), warnings=warnings)


# runtime ledger

OPEN, CLOSED, VERIFIED, FAILED = "OPEN", "CLOSED", "VERIFIED", "FAILED"


class ClosureLedger:
    """Tracks closure during execution and answers the agent's closure_ledger tool calls.

    R_c = number of unfinished actions in the current plan that can change c. R_c = 0 means c is CLOSED
    and should be verified; a later action that can change a VERIFIED constraint REOPENS it (unless
    reopen=False, the ablation that keeps stale verifications).

    Online edge learning: a VERIFIED constraint that later fails a check, with no believed writer started
    in between, proves the dependency graph missed an edge; every step finished since that verification
    is added as a writer of it. report_change during an active step adds that step as a writer.
    """

    def __init__(self, graph: TaskGraph, schedule: Schedule, reopen: bool = True):
        self.graph = graph
        self.spec = POLICIES[schedule.policy]
        self.reopen_enabled = reopen
        self.constraints: dict[str, Constraint] = {c.id: c for c in graph.constraints}
        self.steps: dict[str, Action] = {s.id: s for s in schedule.steps}
        self.order: list[str] = [s.id for s in schedule.steps]
        self.schedule = schedule
        self.done: set[str] = set()
        self.active: Optional[str] = None
        self.verdict: dict[str, Optional[bool]] = {c: None for c in self.constraints}  # None = unverified
        self.evidence: dict[str, str] = {}
        self.events: list[dict] = []
        self.actions_finished = 0
        self.metrics = dict(
            verifications=0, failed_verifications=0, premature_verifications_rejected=0,
            reopened_after_verify=0, reopen_refusals=0, commit_blocks=0, completion_blocks=0,
            unplanned_steps=0, mutating_actions_in_read_only_step=0, unattributed_mutating_actions=0,
            learned_edges=0,
        )
        self._closed: set[str] = {c for c in self.constraints if self.is_closed(c)}

    # -- queries --
    def affects(self, step_id: str) -> list[str]:
        return [c for c in self.steps[step_id].affects if c in self.constraints]

    def writers(self, cid: str) -> list[str]:
        return [sid for sid in self.order if cid in self.steps[sid].affects]

    def pending_writers(self, cid: str) -> list[str]:
        return [w for w in self.writers(cid) if w not in self.done]

    def remaining(self, cid: str) -> int:
        """R_c."""
        return len(self.pending_writers(cid))

    def is_closed(self, cid: str) -> bool:
        return not self.pending_writers(cid)

    def status(self, cid: str) -> str:
        v = self.verdict[cid]
        if v is True:
            return VERIFIED
        if v is False:
            return FAILED
        return CLOSED if self.is_closed(cid) else OPEN

    def next_step(self) -> Optional[str]:
        return next((s for s in self.order if s not in self.done), None)

    def unverified(self, cids=None) -> list[str]:
        return [c for c in (cids if cids is not None else self.constraints) if self.verdict[c] is not True]

    def status_line(self) -> str:
        parts = []
        for cid in self.constraints:
            st = self.status(cid)
            if st == OPEN and self.spec.closure_aware:
                st += f" (R={self.remaining(cid)}: {', '.join(self.pending_writers(cid))})"
            parts.append(f"{cid} {st}")
        nxt = self.next_step()
        return "Ledger: " + "; ".join(parts) + (f". Next step: {nxt}" if nxt else ". All steps done")

    # -- transitions --
    def _log(self, event: str, **kw):
        self.events.append({"event": event, "t": self.actions_finished, **kw})

    def _reopen(self, cids: list[str], by: str):
        for cid in cids:
            if self.verdict[cid] is True:
                self.metrics["reopened_after_verify"] += 1
            self.verdict[cid] = None
            self.done.discard(verify_step_id(cid))
            self._log("reopened", constraint=cid, by=by)

    def _newly_closed(self) -> list[str]:
        now = {c for c in self.constraints if self.is_closed(c)}
        fresh = sorted(now - self._closed)
        self._closed = now
        return fresh

    def start_step(self, step_id: str, force_reopen: bool = False) -> str:
        step = self.steps.get(step_id)
        if step is None:
            return f"ERROR: unknown step {step_id}. Use add_step for unplanned work. {self.status_line()}"
        if step.kind == COMMIT:
            return self.request_commit(step_id)
        if step.kind == VERIFY:
            self.active = step_id
            return f"Verifying {step.verifies}: look at the screen, then call verify. {self.status_line()}"
        affected = self.affects(step_id)
        verified = [c for c in affected if self.verdict[c] is True]
        if verified and self.spec.closure_aware and self.reopen_enabled and not force_reopen:
            self.metrics["reopen_refusals"] += 1
            self._log("reopen_refused", step=step_id, constraints=verified)
            return (f"REFUSED: {step_id} can change {', '.join(verified)}, already VERIFIED. Avoid reopening "
                    f"verified constraints. If this change is really needed, call start_step again with "
                    f"force_reopen=true; they will need re-verifying afterwards.")
        if self.reopen_enabled:
            self._reopen([c for c in affected if self.verdict[c] is not None], by=step_id)
        else:
            self._reopen([c for c in affected if self.verdict[c] is False], by=step_id)
        self.done.discard(step_id)
        self._closed -= set(affected)
        self.active = step_id
        self._log("start", step=step_id)
        return f"Started {step_id}: {step.description}. {self.status_line()}"

    def finish_step(self, step_id: str) -> str:
        if step_id not in self.steps:
            return f"ERROR: unknown step {step_id}. {self.status_line()}"
        self.done.add(step_id)
        if self.steps[step_id].kind != VERIFY:
            self.actions_finished += 1
        if self.active == step_id:
            self.active = None
        self._log("finish", step=step_id)
        msg = f"Finished {step_id}."
        for cid in self._newly_closed():
            if self.verdict[cid] is None:
                self._log("closed", constraint=cid, after=step_id)
                if self.spec.closure_aware:
                    c = self.constraints[cid]
                    msg += (f" {cid} is now CLOSED (no remaining step can change it): verify it now"
                            f" - {c.description}" + (f"; check: {c.check}" if c.check else "") + ".")
        return f"{msg} {self.status_line()}"

    def _learn(self, cid: str, step_ids: list[str], why: str) -> list[str]:
        new = [s for s in dict.fromkeys(step_ids)
               if s in self.steps and self.steps[s].kind not in (VERIFY, COMMIT) and cid not in self.steps[s].affects]
        for s in new:
            self.steps[s].affects = self.steps[s].affects + [cid]
        if new:
            self.metrics["learned_edges"] += len(new)
            self._log("learned_edges", constraint=cid, steps=new, why=why)
        return new

    def _finished_since_verified(self, cid: str) -> list[str]:
        since = next((i for i in range(len(self.events) - 1, -1, -1)
                      if self.events[i]["event"] == "verified" and self.events[i]["constraint"] == cid), None)
        if since is None:
            return []
        return [e["step"] for e in self.events[since + 1:] if e["event"] == "finish"]

    def verify(self, cid: str, passed: bool, evidence: str = "") -> str:
        if cid not in self.constraints:
            return f"ERROR: unknown constraint {cid}. {self.status_line()}"
        pending = self.pending_writers(cid)
        if pending and self.spec.closure_aware:
            self.metrics["premature_verifications_rejected"] += 1
            self._log("premature_verify", constraint=cid, pending=pending)
            return (f"DEFERRED: {cid} is still OPEN; {', '.join(pending)} can still change it, so checking now "
                    f"would go stale. Verify after they are finished. {self.status_line()}")
        learned = []
        if not passed and self.verdict[cid] is True:  # broke after verification without a believed writer
            learned = self._learn(cid, self._finished_since_verified(cid), "verified constraint failed later")
        self.verdict[cid] = bool(passed)
        self.evidence[cid] = evidence
        vid = next((s for s in self.order if self.steps[s].verifies == cid and s not in self.done), None)
        if vid:
            self.done.add(vid)
            if self.active == vid:
                self.active = None
        self.metrics["verifications"] += 1
        self._log("verified" if passed else "verify_failed", constraint=cid, evidence=evidence)
        if passed:
            return f"{cid} VERIFIED and recorded. Avoid actions that would change it. {self.status_line()}"
        self.metrics["failed_verifications"] += 1
        writers = ", ".join(self.writers(cid)) or "a new step"
        note = f"Likely culprits (now tracked as affecting {cid}): {', '.join(learned)}. " if learned else ""
        return (f"{cid} FAILED. {note}Fix it by redoing a step that affects it ({writers}: start_step) or add_step with "
                f"affects=[{cid}], then verify again once it closes. If it cannot be satisfied, say [INFEASIBLE]. "
                f"{self.status_line()}")

    def request_commit(self, step_id: str) -> str:
        step = self.steps.get(step_id)
        if step is None:
            return f"ERROR: unknown step {step_id}. {self.status_line()}"
        required = [c for c, gates in self.schedule.required_for.items() if step_id in gates]
        blocked = self.unverified(required)
        if blocked:
            self.metrics["commit_blocks"] += 1
            self._log("commit_blocked", step=step_id, constraints=blocked)
            detail = "; ".join(f"{c} {self.status(c)}" for c in blocked)
            return f"BLOCKED: do not perform {step_id} yet. Required constraints not verified: {detail}."
        self.active = step_id
        self._log("commit_approved", step=step_id)
        return f"APPROVED: perform {step_id} ({step.description}) now, then finish_step. {self.status_line()}"

    def add_step(self, description: str, affects: list[str], kind: str = EDIT) -> str:
        """Dynamic replanning: a new action joins the plan. Constraints it can change reopen."""
        n = len(self.steps) + 1
        while f"A{n}" in self.steps:
            n += 1
        sid = f"A{n}"
        kind = kind if kind in STEP_KINDS and kind != VERIFY else EDIT
        unknown = [c for c in affects or [] if c not in self.constraints]
        step = Action(id=sid, description=description, kind=kind,
                      affects=[c for c in affects or [] if c in self.constraints])
        self.steps[sid] = step
        # Place it before the first unfinished irreversible action, otherwise at the end
        at = next((i for i, s in enumerate(self.order) if self.steps[s].kind == COMMIT and s not in self.done),
                  len(self.order))
        self.order.insert(at, sid)
        self._closed -= set(step.affects)
        self.metrics["unplanned_steps"] += 1
        self._log("add_step", step=sid, affects=step.affects, kind=kind)
        note = f" Ignored unknown constraints {unknown}." if unknown else ""
        reopens = [c for c in step.affects if self.verdict[c] is True]
        if reopens and self.reopen_enabled:
            note += f" It can change {', '.join(reopens)}: they will REOPEN when it starts."
        return f"Added {sid}.{note} Call start_step {sid} before doing it. {self.status_line()}"

    def report_change(self, affects: list[str], note: str = "") -> str:
        """An unplanned state change already happened: verifications of those constraints are stale."""
        hit = [c for c in affects or [] if c in self.constraints and self.verdict[c] is not None]
        self._log("report_change", affects=affects, note=note)
        if self.active:
            for c in affects or []:
                if c in self.constraints:
                    self._learn(c, [self.active], "report_change during step")
        if self.reopen_enabled:
            self._reopen(hit, by="report_change")
        if not hit:
            return f"Noted; no verified constraint among {affects}. {self.status_line()}"
        return f"{', '.join(hit)} unverified again; re-verify once closed. {self.status_line()}"

    def on_computer_action(self, action: Optional[str]) -> None:
        if action not in MUTATING_ACTIONS:
            return
        if self.active is None:
            self.metrics["unattributed_mutating_actions"] += 1
        elif self.steps[self.active].kind in READ_ONLY_KINDS:
            self.metrics["mutating_actions_in_read_only_step"] += 1

    def completion_gate(self) -> list[str]:
        """Constraints that block declaring the task done."""
        return self.unverified() if self.spec.completion_gate else []

    def block_completion(self) -> str:
        self.metrics["completion_blocks"] += 1
        missing = self.completion_gate()
        self._log("completion_blocked", constraints=missing)
        lines = []
        for cid in missing:
            c, st = self.constraints[cid], self.status(cid)
            hint = {OPEN: f"finish {', '.join(self.pending_writers(cid))} first, then verify",
                    CLOSED: "verify it now", FAILED: "failed, fix it or say [INFEASIBLE]"}[st]
            lines.append(f"- {cid} {st}: {c.description} ({hint})")
        return ("[Constraint closure gate] You tried to finish, but these constraints are not VERIFIED:\n"
                + "\n".join(lines) + "\nVerify them with closure_ledger (or fix them), then finish.")

    def apply(self, op_input: dict) -> str:
        """Dispatch one closure_ledger tool call."""
        op = op_input.get("op")
        try:
            if op == "start_step":
                return self.start_step(op_input["step_id"], bool(op_input.get("force_reopen")))
            if op == "finish_step":
                return self.finish_step(op_input["step_id"])
            if op == "verify":
                return self.verify(op_input["constraint_id"], bool(op_input.get("passed")), op_input.get("evidence", ""))
            if op == "request_commit":
                return self.request_commit(op_input["step_id"])
            if op == "add_step":
                return self.add_step(op_input.get("description", ""), op_input.get("affects") or [],
                                     op_input.get("kind", EDIT))
            if op == "report_change":
                return self.report_change(op_input.get("affects") or [], op_input.get("description", ""))
            if op == "status":
                return self.status_line()
        except KeyError as e:
            return f"ERROR: op {op} needs field {e}. {self.status_line()}"
        return f"ERROR: unknown op {op!r}. {self.status_line()}"

    def stale_verifications(self) -> int:
        """Passed verifications later invalidated by a step that can change the constraint."""
        live: dict[str, bool] = {}
        stale = 0
        for e in self.events:
            if e["event"] == "verified":
                live[e["constraint"]] = True
            elif e["event"] == "start" and self.steps[e["step"]].kind != VERIFY:
                for c in self.affects(e["step"]):
                    if live.pop(c, False):
                        stale += 1
            elif e["event"] == "report_change":
                for c in e["affects"] or []:
                    if live.pop(c, False):
                        stale += 1
        return stale

    def report(self) -> dict:
        passed = sum(1 for e in self.events if e["event"] == "verified")
        stale = self.stale_verifications()
        return {
            "policy": self.schedule.policy,
            "reopen": self.reopen_enabled,
            "constraints": [asdict(c) | {"status": self.status(c.id), "evidence": self.evidence.get(c.id)}
                            for c in self.constraints.values()],
            "schedule": [asdict(self.steps[s]) | {"done": s in self.done} for s in self.order],
            "planner_order": self.schedule.planner_order,
            "closure_point": self.schedule.closure_point,
            "objective": self.schedule.objective,
            "planner_objective": self.schedule.planner_objective,
            "required_for": self.schedule.required_for,
            "warnings": self.schedule.warnings,
            "metrics": self.metrics | {"stale_verifications": stale,
                                       "stale_verification_rate": round(stale / passed, 3) if passed else None},
            "events": self.events,
        }


def render_plan(graph: TaskGraph, schedule: Schedule) -> str:
    """Plan text handed to the executing agent alongside the task."""
    spec = POLICIES[schedule.policy]
    lines = ["<constraint_closure_plan>", "Constraints:"]
    for c in graph.constraints:
        gates = schedule.required_for.get(c.id)
        req = f"; must be verified before {', '.join(gates)}" if gates else ""
        lines.append(f"  {c.id} (weight {c.weight:g}): {c.description}" + (f" check: {c.check}" if c.check else "") + req)
    if spec.verify == "closure":
        lines.append(f"Schedule (reordered so constraints close early: closure cost {schedule.objective:g} vs "
                     f"{schedule.planner_objective:g} in the original plan; each VERIFY sits right after the last "
                     f"step that can change its constraint):")
    else:
        lines.append("Schedule:")
    for i, s in enumerate(schedule.steps, 1):
        tag = s.kind.upper()
        if s.affects:
            tag += f" affects {', '.join(s.affects)}"
        if s.requires and s.kind != VERIFY:
            tag += f"; after {', '.join(s.requires)}"
        lines.append(f"  {i}. {s.id} [{tag}] {s.description}")
    lines.append("</constraint_closure_plan>")
    return "\n".join(lines)
