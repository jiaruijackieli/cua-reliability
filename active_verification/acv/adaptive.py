"""Exact adaptive verification within one finite action opportunity.

This is a Bellman reference policy for the declared factorized model, not a new
planning principle or a globally optimal long-horizon policy. Each relevant
predicate may be read once. Query failures and cross-predicate dependence are
not modeled. The exponential solver deliberately rejects >8 available reads.
"""
from __future__ import annotations

from functools import lru_cache
import math
from typing import Iterable, Sequence

from .core import (ConstraintSpec, Decision, EvidenceLedger, _number,
                   _probability, posterior_probability, predict_probability)


def choose_adaptive(
    specs: Sequence[ConstraintSpec], ledger: EvidenceLedger, now: float, *,
    defer_cost: float, action_latency: float = 0.0,
    risk_limit: float | None = None, excluded: Iterable[str] = (),
    cost_multiplier: float = 1.0, max_depth: int | None = None,
) -> Decision:
    """Choose a first read, act, or defer by adaptive finite-tree search.

    With max_depth=None the tree considers every remaining read at most once.
    A depth limit applies to this planning call, not an episode-wide read budget.
    Recompute after executing the returned singleton read. At full depth this
    implements the optimized continuation, under the supplied model. It can
    stop on every branch; future query costs are charged only on visited branches.

    All facts age during each query and action latency. Expected loss includes
    additive violation loss, paid reads and fixed deferral cost. It omits future
    opportunities, planning CPU time, and failure recovery. No truth is accepted.
    """
    _number(defer_cost, "defer_cost", minimum=0.0)
    _number(action_latency, "action_latency", minimum=0.0)
    _number(cost_multiplier, "cost_multiplier", minimum=0.0)
    if risk_limit is not None:
        _probability(risk_limit, "risk_limit")
    if max_depth is not None and (isinstance(max_depth, bool)
                                 or not isinstance(max_depth, int) or max_depth < 1):
        raise ValueError("max_depth must be None or a positive integer")
    ledger._validate_time(now)
    relevant = tuple(specs)
    if any(not isinstance(spec, ConstraintSpec) for spec in relevant):
        raise ValueError("specs must contain ConstraintSpec instances")
    if len({spec.key for spec in relevant}) != len(relevant):
        raise ValueError("relevant specs must have unique keys")
    for spec in relevant:
        if spec.key not in ledger._specs:
            raise KeyError(f"unknown constraint: {spec.key}")
        if spec != ledger._specs[spec.key]:
            raise ValueError(f"planner and ledger specifications differ: {spec.key}")
    probabilities = tuple(ledger.probability(spec.key, now) for spec in relevant)
    excluded_keys = set(excluded)
    candidates = tuple(i for i, spec in enumerate(relevant) if spec.key not in excluded_keys)
    if len(candidates) > 8:
        raise ValueError("exact adaptive search supports at most 8 available predicates")
    depth = len(candidates) if max_depth is None else min(max_depth, len(candidates))

    def advance(beliefs: tuple[float, ...], duration: float) -> tuple[float, ...]:
        if duration == 0.0:
            return beliefs
        return tuple(predict_probability(p, duration, spec.stationary_unsafe, spec.drift_rate)
                     for p, spec in zip(beliefs, relevant))

    def terminal(beliefs: tuple[float, ...]) -> tuple[float, str, float]:
        projected = advance(beliefs, action_latency)
        action_loss = math.fsum(spec.violation_cost * p for spec, p in zip(relevant, projected))
        risk = min(1.0, math.fsum(projected))
        if (risk_limit is None or risk <= risk_limit) and action_loss <= defer_cost:
            return action_loss, "act", risk
        return float(defer_cost), "defer", risk

    @lru_cache(maxsize=None)
    def solve(beliefs: tuple[float, ...], remaining: tuple[int, ...], budget: int
              ) -> tuple[float, int | None]:
        best_loss = terminal(beliefs)[0]
        best_index = None
        if budget == 0 or best_loss == 0.0:
            return best_loss, best_index
        for index in remaining:
            spec = relevant[index]
            cost = spec.query_cost * cost_multiplier
            # Continuation costs are nonnegative, so this lower bound is exact.
            if cost >= best_loss:
                continue
            current = advance(beliefs, spec.query_latency)
            p, error = current[index], spec.observation_error
            remaining_after = tuple(i for i in remaining if i != index)
            terms = [cost]
            for unsafe, weight in (
                (False, (1.0 - p) * (1.0 - error) + p * error),
                (True, p * (1.0 - error) + (1.0 - p) * error),
            ):
                if weight == 0.0:
                    continue
                updated = list(current)
                updated[index] = posterior_probability(p, unsafe, error)
                continuation = solve(tuple(updated), remaining_after, budget - 1)[0]
                terms.append(weight * continuation)
            expected = math.fsum(terms)
            tolerance = 8.0 * max(math.ulp(best_loss), math.ulp(expected))
            if expected < best_loss - tolerance:
                best_loss, best_index = expected, index
        return best_loss, best_index

    baseline, kind, risk = terminal(probabilities)
    value, first = solve(probabilities, candidates, depth)
    if first is not None:
        return Decision("verify", (relevant[first].key,), value, baseline - value,
                        "Adaptive verification lowers modeled loss; replan after this read.", risk)
    return Decision(kind, (), baseline, 0.0,
                    "No adaptive verification tree improves the admissible terminal decision.", risk)
