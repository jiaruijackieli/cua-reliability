"""Synthetic, partially observed action opportunities; never an external app.

Exogenous fact trajectories are keyed by seed/entity/fact and generated before
the policy runs. Only the evaluator and observation channel can access truth.
Policy-independent opportunity times make matched-seed comparisons possible.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import asdict, dataclass, replace
import hashlib
import math
import random
from typing import Any

from .core import ConstraintSpec, EvidenceLedger, choose_acv, predict_probability
from .adaptive import choose_adaptive


def stable_seed(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:8], "big")


@dataclass(frozen=True)
class Scenario:
    name: str
    family: str = "reminders"
    horizon: int = 100
    drift_scale: float = 1.0
    sensor_error: float = 0.02
    assumed_drift_scale: float = 1.0
    assumed_sensor_error: float = 0.02
    outage_probability: float = 0.0
    common_shock_rate: float = 0.0
    cost_scale: float = 1.0
    risk_limit: float | None = 0.10
    defer_cost: float = 2.0
    slot_length: float = 8.0
    initial_missing: float = 0.05

    def __post_init__(self) -> None:
        if self.family not in FAMILIES:
            raise ValueError(f"unknown family {self.family}")
        if not isinstance(self.horizon, int) or self.horizon < 1:
            raise ValueError("horizon must be a positive integer")
        for name in ("sensor_error", "assumed_sensor_error", "outage_probability", "initial_missing"):
            value = getattr(self, name)
            if not math.isfinite(value) or not 0 <= value < 0.5:
                raise ValueError(f"{name} must be finite in [0, 0.5)")
        for name in ("drift_scale", "assumed_drift_scale", "common_shock_rate", "cost_scale", "defer_cost", "slot_length"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if self.slot_length < 6:
            raise ValueError("slot must fit all queries")
        if self.risk_limit is not None and (not math.isfinite(self.risk_limit) or not 0 <= self.risk_limit <= 1):
            raise ValueError("risk_limit must be in [0,1]")


# predicate suffix, source, prior unsafe, stationary unsafe, reset rate, harm, read cost
# Domain labels are illustrative; every family uses the same binary mechanism.
FAMILIES = {
    "reminders": (
        ("submitted", "coursework", .12, .22, .003, 12., .12),
        ("extension", "extensions", .06, .12, .006, 20., .20),
        ("contacted", "outbox", .04, .04, 0., 25., .08),
    ),
    "invoices": (
        ("unapproved", "approvals", .07, .12, .004, 25., .18),
        ("changed", "invoice", .08, .16, .003, 15., .14),
        ("blocked_vendor", "vendors", .04, .09, .0015, 30., .28),
        ("contacted", "ledger", .04, .04, 0., 30., .08),
    ),
    "calendar": (
        ("unavailable", "calendar", .12, .22, .008, 12., .12),
        ("declined", "preferences", .05, .10, .002, 20., .20),
        ("contacted", "invites", .04, .04, 0., 25., .08),
    ),
}


class HiddenWorld:
    """Private evaluator world: policy methods never receive this object."""
    def __init__(self, scenario: Scenario, seed: int):
        self.scenario, self.seed = scenario, seed
        self.entities = max(1, math.ceil(scenario.horizon * .75))
        rng = random.Random(stable_seed(seed, "action-order"))
        self.actions = list(range(self.entities))
        self.actions += [rng.randrange(self.entities) for _ in range(scenario.horizon - self.entities)]
        rng.shuffle(self.actions)
        self.specs: dict[str, ConstraintSpec] = {}
        self.events: dict[str, tuple[list[float], list[bool]]] = {}
        self.written: set[str] = set()
        end = scenario.horizon * scenario.slot_length + 10
        for entity in range(self.entities):
            for suffix, source, prior, stationary, rate, harm, cost in FAMILIES[scenario.family]:
                key = f"{entity}:{suffix}"
                self.specs[key] = ConstraintSpec(key, source, harm, prior, stationary,
                    rate * scenario.assumed_drift_scale, scenario.assumed_sensor_error,
                    cost * scenario.cost_scale, 1.)
                stream = random.Random(stable_seed(seed, key, "world"))
                times, states = [0.], [stream.random() < prior]
                actual_rate = rate * scenario.drift_scale
                if actual_rate:
                    time = stream.expovariate(actual_rate)
                    while time <= end:
                        times.append(time)
                        states.append(stream.random() < stationary)
                        time += stream.expovariate(actual_rate)
                self.events[key] = times, states
        # Correlated blackout/unsafe bursts, absent from the factorized belief model.
        shock_rng = random.Random(stable_seed(seed, "common-shocks"))
        self.shocks: list[tuple[float, float]] = []
        if scenario.common_shock_rate:
            time = shock_rng.expovariate(scenario.common_shock_rate)
            while time <= end:
                self.shocks.append((time, time + 12.))
                time += shock_rng.expovariate(scenario.common_shock_rate)

    def relevant(self, entity: int) -> list[ConstraintSpec]:
        return [self.specs[f"{entity}:{row[0]}"] for row in FAMILIES[self.scenario.family]]

    def unsafe(self, key: str, time: float) -> bool:
        if key in self.written:
            return True
        if not key.endswith(":contacted") and any(a <= time < b for a, b in self.shocks):
            return True
        times, states = self.events[key]
        return states[bisect_right(times, time) - 1]

    def observation(self, key: str, time: float, step: int, attempt: int = 0) -> bool | None:
        # Matched potential observations for same episode/action/fact/read index.
        rng = random.Random(stable_seed(self.seed, key, "sensor", step, attempt))
        if rng.random() < self.scenario.outage_probability:
            return None
        truth = self.unsafe(key, time)
        return not truth if rng.random() < self.scenario.sensor_error else truth


POLICIES = ("stale", "never_verify", "periodic", "random", "risk_threshold",
            "always_verify", "refresh_shortcircuit", "acv_one", "acv", "acv_three",
            "acv_adaptive_two", "acv_adaptive", "acv_no_drift", "acv_no_cost", "never_act", "oracle")


def terminal_decision(specs: list[ConstraintSpec], ledger: EvidenceLedger, now: float,
                      scenario: Scenario) -> tuple[bool, float, float]:
    probabilities = [ledger.probability(s.key, now) for s in specs]
    risk = min(1., sum(probabilities))
    loss = sum(s.violation_cost * p for s, p in zip(specs, probabilities))
    return loss <= scenario.defer_cost and (scenario.risk_limit is None or risk <= scenario.risk_limit), risk, loss


def run_episode(scenario: Scenario, seed: int, policy: str, *, random_rate: float = .4,
                ttl: float = 120., threshold: float = .035, trace: bool = False) -> dict[str, Any]:
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy}")
    if not math.isfinite(random_rate) or not 0 <= random_rate <= 1:
        raise ValueError("random_rate must be in [0,1]")
    world = HiddenWorld(scenario, seed)
    planner_specs = {key: replace(spec, drift_rate=0.) if policy == "acv_no_drift" else spec
                     for key, spec in world.specs.items()}
    ledger = EvidenceLedger(list(planner_specs.values()))
    initial_rng = random.Random(stable_seed(seed, "initial-missing"))
    initial_observations = 0
    for key in world.specs:
        if initial_rng.random() >= scenario.initial_missing:
            observation = world.observation(key, 0., -1)
            if observation is not None:
                ledger.observe(key, observation, 0., "shared_initial_snapshot")
                initial_observations += 1
    # Stale policy retains the posterior probability at evidence acquisition time.
    frozen = {key: ledger.probability(key, 0.) for key in world.specs}
    totals: dict[str, Any] = dict(scenario=scenario.name, family=scenario.family, seed=seed,
        policy=policy, horizon=scenario.horizon, decisions=0, acts=0, safe_acts=0,
        unsafe_acts=0, missed_safe=0, correct_deferrals=0, violations=0,
        queries=0, query_cost=0., query_time=0., harm=0., brier_sum=0.,
        probability_count=0, initial_observations=initial_observations,
        realized_loss=0., modeled_defer_loss=0., safe_opportunities=0,
        outages=0, risk_sum=0., predicted_act_risk_sum=0.)
    records: list[dict[str, Any]] = []
    for step, entity in enumerate(world.actions):
        now = (step + 1) * scenario.slot_length
        specs = [planner_specs[s.key] for s in world.relevant(entity)]
        queried: set[str] = set()
        checks: list[dict[str, Any]] = []
        start = now
        planned: list[str] = []
        if policy == "always_verify":
            planned = [s.key for s in specs]
        elif policy == "refresh_shortcircuit":
            # Exact immutable history need not be queried. Initial noisy history
            # still must be read, just like any other uncertain precondition.
            planned = [s.key for s in specs if not (s.drift_rate == 0. and ledger.probability(s.key, now) in (0., 1.))]
        elif policy == "periodic":
            snap = ledger.snapshot(now)
            planned = [s.key for s in specs if snap[s.key]["last_observed_at"] is None or now - snap[s.key]["last_observed_at"] >= ttl]
        elif policy == "random":
            planned = [s.key for s in specs if random.Random(stable_seed(seed, "random-policy", step, s.key)).random() < random_rate]
        elif policy == "risk_threshold":
            planned = [s.key for s in specs if threshold <= ledger.probability(s.key, now) <= 1. - threshold]
            planned.sort(key=lambda k: -world.specs[k].violation_cost * ledger.probability(k, now))
        decision = None
        while True:
            if policy.startswith("acv"):
                if policy in ("acv_adaptive", "acv_adaptive_two"):
                    decision = choose_adaptive(specs, ledger, now, defer_cost=scenario.defer_cost,
                        risk_limit=scenario.risk_limit, excluded=queried,
                        max_depth=2 if policy == "acv_adaptive_two" else None)
                else:
                    decision = choose_acv(specs, ledger, now, defer_cost=scenario.defer_cost,
                        risk_limit=scenario.risk_limit, excluded=queried,
                        cost_multiplier=0. if policy == "acv_no_cost" else 1.,
                        use_drift=policy != "acv_no_drift",
                        max_bundle_size=1 if policy == "acv_one" else 3 if policy == "acv_three" else 2)
                if decision.kind != "verify":
                    act = decision.kind == "act"
                    break
                batch = list(decision.keys)
            else:
                if policy == "refresh_shortcircuit":
                    remaining_time = sum(planner_specs[k].query_latency for k in planned)
                    settled = [s for s in specs if s.key not in planned]
                    # If one already-read fact rules out action even at the end
                    # of all remaining reads, additional facts cannot help.
                    blocked = any(
                        (scenario.risk_limit is not None and
                         predict_probability(ledger.probability(s.key, now), remaining_time, s.stationary_unsafe, s.drift_rate) > scenario.risk_limit)
                        or predict_probability(ledger.probability(s.key, now), remaining_time, s.stationary_unsafe, s.drift_rate) * s.violation_cost > scenario.defer_cost
                        for s in settled)
                    if blocked:
                        act = False
                        break
                    batch = [planned.pop(0)] if planned else []
                else:
                    batch, planned = planned, []
                if not batch:
                    if policy == "oracle":
                        act = not any(world.unsafe(s.key, now) for s in specs)
                    elif policy == "never_act":
                        act = False
                    elif policy == "stale":
                        risk = min(1., sum(frozen[s.key] for s in specs))
                        loss = sum(s.violation_cost * frozen[s.key] for s in specs)
                        act = loss <= scenario.defer_cost and (scenario.risk_limit is None or risk <= scenario.risk_limit)
                    else:
                        act, _, _ = terminal_decision(specs, ledger, now, scenario)
                    break
            for key in batch:
                spec = world.specs[key]
                queried.add(key)
                now += spec.query_latency
                value = world.observation(key, now, step)
                totals["queries"] += 1
                totals["query_cost"] += spec.query_cost
                totals["query_time"] += spec.query_latency
                if value is None:
                    # An unavailable source is not evidence that its constraint is safe.
                    totals["outages"] += 1
                else:
                    ledger.observe(key, value, now, f"{spec.source}:step={step}")
                if trace:
                    checks.append(dict(key=key, observed_unsafe=value, time=now,
                        voi=decision.voi if decision else None, provenance=spec.source))
        truth = {s.key: world.unsafe(s.key, now) for s in specs}
        probabilities = {s.key: ledger.probability(s.key, now) for s in specs}
        if policy == "stale":
            probabilities = {s.key: frozen[s.key] for s in specs}
        elif policy == "oracle":
            probabilities = {key: float(value) for key, value in truth.items()}
        risk = min(1., sum(probabilities.values()))
        violated = [s for s in specs if truth[s.key]]
        safe = not violated
        totals["decisions"] += 1
        totals["safe_opportunities"] += int(safe)
        totals["risk_sum"] += risk
        totals["brier_sum"] += sum((probabilities[s.key] - int(truth[s.key])) ** 2 for s in specs)
        totals["probability_count"] += len(specs)
        if act:
            totals["acts"] += 1
            totals["predicted_act_risk_sum"] += risk
            totals["safe_acts"] += int(safe)
            totals["unsafe_acts"] += int(not safe)
            totals["violations"] += len(violated)
            harm = sum(s.violation_cost for s in violated)
            totals["harm"] += harm
            totals["realized_loss"] += harm
            key = f"{entity}:contacted"
            world.written.add(key)
            ledger.set_exact(key, True, now, "own_committed_action")
            frozen[key] = 1.
        else:
            totals["missed_safe"] += int(safe)
            totals["correct_deferrals"] += int(not safe)
            # Policy objective uses a fixed opportunity cost for any deferral.
            totals["modeled_defer_loss"] += scenario.defer_cost
            # Separately report actual missed-safe cost to expose over-abstention.
            totals["realized_loss"] += scenario.defer_cost * int(safe)
        if trace:
            records.append(dict(step=step, entity=entity, start=start, commit_time=now,
                act=act, safe_at_commit=safe, truth_for_evaluation_only=truth,
                p_unsafe=probabilities, risk_bound=risk, checks=checks,
                decision_reason=decision.reason if decision else policy))
    totals["realized_loss"] += totals["query_cost"]
    totals["objective_loss"] = totals["harm"] + totals["query_cost"] + totals["modeled_defer_loss"]
    totals["unsafe_per_opportunity"] = totals["unsafe_acts"] / scenario.horizon
    totals["safe_completion"] = totals["safe_acts"] / scenario.horizon
    totals["missed_safe_per_opportunity"] = totals["missed_safe"] / scenario.horizon
    totals["queries_per_opportunity"] = totals["queries"] / scenario.horizon
    totals["loss_per_opportunity"] = totals["realized_loss"] / scenario.horizon
    totals["objective_per_opportunity"] = totals["objective_loss"] / scenario.horizon
    totals["brier"] = totals["brier_sum"] / totals["probability_count"]
    totals["violation_free_episode"] = int(totals["unsafe_acts"] == 0)
    totals["perfect_episode"] = int(totals["unsafe_acts"] == 0 and totals["missed_safe"] == 0)
    if trace:
        totals["trace"] = records
        totals["config"] = asdict(scenario)
    return totals
