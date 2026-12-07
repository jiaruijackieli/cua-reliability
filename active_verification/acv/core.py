"""Evidence tracking and finite-horizon active constraint verification.

The planner consumes beliefs, never hidden environment state. Its loss model is
the sum of constraint-specific expected violation costs. A union bound is used
for the optional probability cap; neither quantity is an empirical guarantee.

Beliefs follow a continuous-time two-state process with transition rates
``safe -> unsafe = drift_rate * stationary_unsafe`` and
``unsafe -> safe = drift_rate * (1 - stationary_unsafe)``. Sensor errors are
symmetric. Joint measurement branches assume independent constraint states and
sensor noise; the marginal union bound itself does not require independence.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import permutations
import math
from numbers import Real
from typing import Iterable, Sequence


def _number(value: float, name: str, *, minimum: float | None = None) -> None:
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite real number")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")


def _probability(value: float, name: str) -> None:
    _number(value, name, minimum=0.0)
    if value > 1.0:
        raise ValueError(f"{name} must be <= 1")


def _boolean(value: bool, name: str) -> None:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")


@dataclass(frozen=True)
class ConstraintSpec:
    """One action precondition, expressed as the probability it is unsafe.

    All durations use the same arbitrary time unit. ``drift_rate`` is measured
    per time unit; costs and losses share an arbitrary utility unit. An error
    probability above 0.5 is valid and represents an inverted noisy sensor.
    """

    key: str
    source: str
    violation_cost: float
    prior_unsafe: float
    stationary_unsafe: float
    drift_rate: float
    observation_error: float = 0.01
    query_cost: float = 0.1
    query_latency: float = 1.0

    def __post_init__(self) -> None:
        for name in ("key", "source"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonempty string")
        _number(self.violation_cost, "violation_cost", minimum=0.0)
        if self.violation_cost == 0.0:
            raise ValueError("violation_cost must be positive")
        for name in ("prior_unsafe", "stationary_unsafe", "observation_error"):
            _probability(getattr(self, name), name)
        for name in ("drift_rate", "query_cost", "query_latency"):
            _number(getattr(self, name), name, minimum=0.0)


def predict_probability(p: float, dt: float, stationary: float, rate: float) -> float:
    """Predict an unsafe marginal after ``dt`` without obtaining evidence."""
    _probability(p, "p")
    _number(dt, "dt", minimum=0.0)
    _probability(stationary, "stationary")
    _number(rate, "rate", minimum=0.0)
    # -expm1 is accurate for short intervals, including the exact dt=0 case.
    mixing = -math.expm1(-rate * dt)
    return min(1.0, max(0.0, p + (stationary - p) * mixing))


def posterior_probability(prior: float, observed_unsafe: bool, error: float) -> float:
    """Bayes update for a binary observation with symmetric error.

    A zero-likelihood observation raises ValueError instead of inventing a
    posterior. This occurs, for example, if a perfect sensor contradicts a
    probability-zero event. Callers should repair the misspecified model or
    explicitly invalidate stale evidence in that case.
    """
    _probability(prior, "prior")
    _boolean(observed_unsafe, "observed_unsafe")
    _probability(error, "error")
    unsafe_likelihood = 1.0 - error if observed_unsafe else error
    safe_likelihood = error if observed_unsafe else 1.0 - error
    numerator = prior * unsafe_likelihood
    normalizer = numerator + (1.0 - prior) * safe_likelihood
    if normalizer == 0.0:
        raise ValueError("observation has zero probability under the prior and sensor model")
    return min(1.0, max(0.0, numerator / normalizer))


@dataclass
class _Evidence:
    p_unsafe: float
    belief_time: float = 0.0
    last_observed_at: float | None = None
    last_observed_unsafe: bool | None = None
    provenance: str = "prior"


class EvidenceLedger:
    """Time-stamped marginal beliefs for every known constraint.

    The initial epoch is 0. Mutations must be chronological across the ledger.
    Predictions are nonmutating: looking ahead does not prevent an observation
    at the present time. Reads may not precede the latest committed mutation.
    """

    def __init__(self, specs: Sequence[ConstraintSpec]) -> None:
        self._specs: dict[str, ConstraintSpec] = {}
        self._evidence: dict[str, _Evidence] = {}
        self._committed_time = 0.0
        for spec in specs:
            if not isinstance(spec, ConstraintSpec):
                raise ValueError("specs must contain ConstraintSpec instances")
            if spec.key in self._specs:
                raise ValueError(f"duplicate constraint key: {spec.key}")
            self._specs[spec.key] = spec
            self._evidence[spec.key] = _Evidence(float(spec.prior_unsafe))

    def _validate_time(self, now: float) -> None:
        _number(now, "now", minimum=0.0)
        if now < self._committed_time:
            raise ValueError("time cannot precede the ledger's latest committed evidence")

    def _state(self, key: str, now: float) -> _Evidence:
        self._validate_time(now)
        if key not in self._evidence:
            raise KeyError(f"unknown constraint: {key}")
        return self._evidence[key]

    def probability(self, key: str, now: float) -> float:
        """Return the predictive unsafe probability at ``now``."""
        evidence = self._state(key, now)
        spec = self._specs[key]
        return predict_probability(
            evidence.p_unsafe, now - evidence.belief_time,
            spec.stationary_unsafe, spec.drift_rate,
        )

    def observe(
        self, key: str, observed_unsafe: bool, now: float, provenance: str = ""
    ) -> None:
        """Apply a noisy measurement at its actual observation time."""
        _boolean(observed_unsafe, "observed_unsafe")
        if not isinstance(provenance, str):
            raise ValueError("provenance must be a string")
        prior = self.probability(key, now)
        posterior = posterior_probability(prior, observed_unsafe, self._specs[key].observation_error)
        self._evidence[key] = _Evidence(posterior, float(now), float(now), observed_unsafe, provenance)
        self._committed_time = float(now)

    def set_exact(self, key: str, unsafe: bool, now: float, provenance: str = "") -> None:
        """Record a known event exactly; subsequent time can still erode it."""
        _boolean(unsafe, "unsafe")
        if not isinstance(provenance, str):
            raise ValueError("provenance must be a string")
        self._state(key, now)
        self._evidence[key] = _Evidence(float(unsafe), float(now), float(now), unsafe, provenance)
        self._committed_time = float(now)

    def invalidate(self, key: str, now: float, reason: str) -> None:
        """Forget this constraint's evidence and restore its configured prior."""
        if not isinstance(reason, str):
            raise ValueError("reason must be a string")
        self._state(key, now)
        self._evidence[key] = _Evidence(
            float(self._specs[key].prior_unsafe), float(now), provenance=reason
        )
        self._committed_time = float(now)

    def snapshot(self, now: float) -> dict[str, dict[str, object]]:
        """Return a JSON-serializable snapshot with raw and projected beliefs.

        ``observed_p_unsafe`` is the stored posterior (or restored prior),
        anchored at ``belief_time``. ``p_unsafe`` predicts that belief at
        ``projection_time``. Neither changes the stored evidence.
        """
        self._validate_time(now)
        return {
            key: {
                "p_unsafe": self.probability(key, now),
                "projection_time": float(now),
                "observed_p_unsafe": evidence.p_unsafe,
                "belief_time": evidence.belief_time,
                "last_observed_at": evidence.last_observed_at,
                "last_observed_unsafe": evidence.last_observed_unsafe,
                "provenance": evidence.provenance,
                "source": self._specs[key].source,
            }
            for key, evidence in self._evidence.items()
        }


@dataclass(frozen=True)
class Decision:
    """A next step and its model-predicted cost, not an execution guarantee.

    For verification, ``keys`` is an ordered query bundle; ``expected_loss``
    includes query cost and expected terminal act/defer loss. ``voi`` is the
    improvement over the no-query terminal decision. ``risk_bound`` always
    describes acting immediately (with action latency), before verification.
    """

    kind: str
    keys: tuple[str, ...]
    expected_loss: float
    voi: float
    reason: str
    risk_bound: float


def choose_acv(
    specs: Sequence[ConstraintSpec],
    ledger: EvidenceLedger,
    now: float,
    *,
    defer_cost: float,
    action_latency: float = 0.0,
    risk_limit: float | None = None,
    excluded: Iterable[str] = (),
    cost_multiplier: float = 1.0,
    use_drift: bool = True,
    max_bundle_size: int = 1,
) -> Decision:
    """Choose an ordered verification bundle, action, or deferral.

    Enumerate bundles up to size 3 and their possible binary measurements.
    Every constraint drifts during every query; each observation updates the
    queried constraint at that query's completion time. After the bundle,
    choose the cheaper admissible action or deferral in each branch.

    This is finite lookahead, not a solution of the unrestricted POMDP. Bundle
    execution is open-loop; a controller may instead replan after each query.
    Ties retain input order, including order within a bundle. Only ``specs``
    passed here are relevant; other ledger entries do not add action risk.
    ``use_drift=False`` freezes stored beliefs and all lookahead transitions
    for an explicit no-staleness ablation; it does not alter the ledger.
    """
    _number(defer_cost, "defer_cost", minimum=0.0)
    _number(action_latency, "action_latency", minimum=0.0)
    _number(cost_multiplier, "cost_multiplier", minimum=0.0)
    _boolean(use_drift, "use_drift")
    if risk_limit is not None:
        _probability(risk_limit, "risk_limit")
    if isinstance(max_bundle_size, bool) or not isinstance(max_bundle_size, int) or not 1 <= max_bundle_size <= 3:
        raise ValueError("max_bundle_size must be an integer between 1 and 3")
    ledger._validate_time(now)
    relevant = tuple(specs)
    keys = [spec.key for spec in relevant]
    if len(set(keys)) != len(keys):
        raise ValueError("relevant specs must have unique keys")
    for spec in relevant:
        if spec.key not in ledger._specs:
            raise KeyError(f"unknown constraint: {spec.key}")
        if spec != ledger._specs[spec.key]:
            raise ValueError(f"planner and ledger specifications differ: {spec.key}")
    probabilities = tuple(
        ledger.probability(spec.key, now) if use_drift else ledger._state(spec.key, now).p_unsafe
        for spec in relevant
    )
    excluded_keys = set(excluded)
    candidates = tuple(index for index, spec in enumerate(relevant) if spec.key not in excluded_keys)

    def advance(beliefs: tuple[float, ...], duration: float) -> tuple[float, ...]:
        if not use_drift or duration == 0.0:
            return beliefs
        return tuple(
            predict_probability(p, duration, spec.stationary_unsafe, spec.drift_rate)
            for p, spec in zip(beliefs, relevant)
        )

    def action_estimate(beliefs: tuple[float, ...]) -> tuple[float, float]:
        projected = advance(beliefs, action_latency)
        loss = math.fsum(spec.violation_cost * p for spec, p in zip(relevant, projected))
        bound = min(1.0, math.fsum(projected))
        return loss, bound

    def terminal_loss(beliefs: tuple[float, ...]) -> float:
        action_loss, bound = action_estimate(beliefs)
        if risk_limit is not None and bound > risk_limit:
            return float(defer_cost)
        return min(action_loss, float(defer_cost))

    action_loss, baseline_bound = action_estimate(probabilities)
    feasible = risk_limit is None or baseline_bound <= risk_limit
    baseline_loss = min(action_loss, float(defer_cost)) if feasible else float(defer_cost)

    def expected_terminal(bundle: tuple[int, ...], beliefs: tuple[float, ...], step: int = 0) -> float:
        if step == len(bundle):
            return terminal_loss(beliefs)
        index = bundle[step]
        spec = relevant[index]
        current = advance(beliefs, spec.query_latency)
        p = current[index]
        error = spec.observation_error
        observation_weights = (
            ((1.0 - p) * (1.0 - error) + p * error, False),
            (p * (1.0 - error) + (1.0 - p) * error, True),
        )
        losses = []
        for weight, observed_unsafe in observation_weights:
            if weight == 0.0:
                continue
            updated = list(current)
            updated[index] = posterior_probability(p, observed_unsafe, error)
            losses.append(weight * expected_terminal(bundle, tuple(updated), step + 1))
        return math.fsum(losses)

    best_bundle: tuple[int, ...] = ()
    best_loss = baseline_loss
    for size in range(1, min(max_bundle_size, len(candidates)) + 1):
        for bundle in permutations(candidates, size):
            query_cost = math.fsum(relevant[index].query_cost * cost_multiplier for index in bundle)
            expected_loss = query_cost + expected_terminal(bundle, probabilities)
            # Ignore machine-roundoff-only gains or differences in tied plans.
            tolerance = 8.0 * max(math.ulp(best_loss), math.ulp(expected_loss))
            if expected_loss < best_loss - tolerance:
                best_bundle, best_loss = bundle, expected_loss

    if best_bundle:
        chosen_keys = tuple(relevant[index].key for index in best_bundle)
        return Decision(
            "verify", chosen_keys, best_loss, baseline_loss - best_loss,
            "Expected reduction in terminal loss exceeds the verification cost.",
            baseline_bound,
        )
    if feasible and action_loss <= defer_cost:
        return Decision(
            "act", (), action_loss, 0.0,
            "Action has the lowest admissible expected loss; no query bundle improves it.",
            baseline_bound,
        )
    reason = (
        "The modeled action risk exceeds the probability cap; no query bundle improves deferral."
        if not feasible else
        "Deferral has lower expected loss; no query bundle improves it."
    )
    return Decision("defer", (), float(defer_cost), 0.0, reason, baseline_bound)
