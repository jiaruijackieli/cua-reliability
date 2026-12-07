"""Checks of adaptive verification, including independent policy enumeration.

The reference below integrates complete hidden-state/sensor worlds and exhausts
all legal two-query decision trees. It does not use the planner's posterior or
transition helpers, so agreement tests more than a repeated Bellman recurrence.
"""

from dataclasses import replace
from itertools import product
import math
import random
import unittest

from acv import ConstraintSpec, EvidenceLedger, choose_acv
from acv.adaptive import choose_adaptive


def specification(key="a", **changes):
    values = dict(
        key=key, source="test", violation_cost=10.0, prior_unsafe=0.5,
        stationary_unsafe=0.5, drift_rate=0.0, observation_error=0.0,
        query_cost=0.1, query_latency=0.0,
    )
    values.update(changes)
    return ConstraintSpec(**values)


def exhaustive_two_predicate_loss(specs, defer_cost, risk_limit):
    """Enumerate 74 static-world trees and score their actual outcomes.

    Each queried observation is predetermined in a complete world. Conditional
    risk at a leaf is computed by filtering these worlds, not by Bayes helpers.
    """
    worlds = []
    for truth in product((False, True), repeat=2):
        truth_weight = math.prod(
            spec.prior_unsafe if unsafe else 1 - spec.prior_unsafe
            for spec, unsafe in zip(specs, truth)
        )
        for observations in product((False, True), repeat=2):
            weight = truth_weight * math.prod(
                1 - spec.observation_error if observed == unsafe else spec.observation_error
                for spec, observed, unsafe in zip(specs, observations, truth)
            )
            if weight:
                worlds.append((truth, observations, weight))

    # A terminal leaf is a string; an internal node is (query, safe, unsafe).
    policies = ["act", "defer"]
    for first in (0, 1):
        other = 1 - first
        continuations = ["act", "defer"] + [
            (other, left, right) for left, right in product(("act", "defer"), repeat=2)
        ]
        policies.extend((first, left, right) for left, right in product(continuations, repeat=2))

    def admissible(history):
        if risk_limit is None:
            return True
        matching = [world for world in worlds if all(world[1][i] == value for i, value in history)]
        probability = math.fsum(world[2] for world in matching)
        if not probability:
            return True
        # The gate uses the sum of conditional marginals, capped at one.
        union_bound = min(1., math.fsum(world[2] * sum(world[0]) for world in matching) / probability)
        return union_bound <= risk_limit

    costs = []
    for policy in policies:
        expected = 0.0
        for truth, observations, weight in worlds:
            node, cost, history = policy, 0.0, []
            while isinstance(node, tuple):
                index, safe, unsafe = node
                cost += specs[index].query_cost
                history.append((index, observations[index]))
                node = unsafe if observations[index] else safe
            if node == "act":
                if not admissible(history):
                    expected = math.inf
                    break
                cost += math.fsum(spec.violation_cost * unsafe for spec, unsafe in zip(specs, truth))
            else:
                cost += defer_cost
            expected += weight * cost
        costs.append(expected)
    return min(costs)


class AdaptivePlannerTests(unittest.TestCase):
    def test_matches_independent_enumeration_of_all_two_predicate_trees(self):
        cases = [
            (.5, .5, 0., 0., .1, .1, 2., .1),
            (.12, .37, .03, .15, .08, .25, 3., .2),
            (.7, .08, .2, .05, .15, .02, 2., None),
            (.3, .2, .8, .1, .06, .12, 1.5, .3),
            (.1, .1, .5, .5, .01, .01, 3., .25),
            (.15, .4, 0., .1, 2., 2., 1., .1),
        ]
        for p0, p1, e0, e1, c0, c1, defer, cap in cases:
            specs = [
                specification("a", prior_unsafe=p0, observation_error=e0, query_cost=c0, violation_cost=7.),
                specification("b", prior_unsafe=p1, observation_error=e1, query_cost=c1, violation_cost=13.),
            ]
            with self.subTest(case=(p0, p1, e0, e1, cap)):
                result = choose_adaptive(specs, EvidenceLedger(specs), 0, defer_cost=defer, risk_limit=cap)
                expected = exhaustive_two_predicate_loss(specs, defer, cap)
                self.assertAlmostEqual(result.expected_loss, expected, places=12)

    def test_complementarity_and_adaptive_early_stopping(self):
        specs = [specification("a"), specification("b")]
        ledger = EvidenceLedger(specs)
        shallow = choose_adaptive(specs, ledger, 0, defer_cost=2, max_depth=1)
        adaptive = choose_adaptive(specs, ledger, 0, defer_cost=2)
        bundle = choose_acv(specs, ledger, 0, defer_cost=2, max_bundle_size=2)
        self.assertEqual(shallow.kind, "defer")
        self.assertEqual((adaptive.kind, adaptive.keys), ("verify", ("a",)))
        self.assertAlmostEqual(adaptive.expected_loss, 1.65)
        self.assertAlmostEqual(adaptive.voi, .35)
        self.assertLess(adaptive.expected_loss, bundle.expected_loss)

        ledger.observe("a", True, 0)
        stopped = choose_adaptive(specs, ledger, 0, defer_cost=2, excluded=("a",))
        self.assertEqual(stopped.kind, "defer")
        self.assertEqual(stopped.keys, ())
        safe_ledger = EvidenceLedger(specs)
        safe_ledger.observe("a", False, 0)
        continued = choose_adaptive(specs, safe_ledger, 0, defer_cost=2, excluded=("a",))
        self.assertEqual(continued.keys, ("b",))
        self.assertAlmostEqual(continued.expected_loss, 1.1)

    def test_one_step_matches_existing_evsi_across_drift_noise_and_cost(self):
        rng = random.Random(117)
        for case in range(24):
            specs = [specification(
                str(i), prior_unsafe=rng.uniform(.01, .8), stationary_unsafe=rng.uniform(.02, .6),
                drift_rate=rng.uniform(0, .3), query_latency=rng.uniform(0, 2),
                observation_error=rng.uniform(0, .3), query_cost=rng.uniform(.01, .4),
                violation_cost=rng.uniform(1, 20),
            ) for i in range(1 + case % 4)]
            ledger = EvidenceLedger(specs)
            kwargs = dict(defer_cost=2.5, action_latency=.3, risk_limit=None if case % 2 else .2,
                          excluded=("0",) if case % 3 == 0 else (), cost_multiplier=.4)
            with self.subTest(case=case):
                expected = choose_acv(specs, ledger, 3, max_bundle_size=1, **kwargs)
                actual = choose_adaptive(specs, ledger, 3, max_depth=1, **kwargs)
                self.assertEqual((actual.kind, actual.keys), (expected.kind, expected.keys))
                self.assertAlmostEqual(actual.expected_loss, expected.expected_loss, places=12)
                self.assertAlmostEqual(actual.voi, expected.voi, places=12)
                self.assertAlmostEqual(actual.risk_bound, expected.risk_bound, places=12)

    def test_dynamic_constraint_is_queried_last_and_earlier_information_ages(self):
        changing = specification("changing", stationary_unsafe=1, drift_rate=.8)
        stable = specification("stable", query_latency=1)
        specs = [changing, stable]
        result = choose_adaptive(specs, EvidenceLedger(specs), 0, defer_cost=2)
        self.assertEqual(result.keys, ("stable",))
        # Half the stable readings terminate early; the other half need a
        # changing-fact query, whose unsafe prior has aged through that read.
        self.assertAlmostEqual(result.expected_loss, 2.15 - .5 * math.exp(-.8))

    def test_action_delay_changes_gate_even_with_presently_safe_evidence(self):
        spec = specification(prior_unsafe=0, stationary_unsafe=1, drift_rate=1, query_cost=100)
        ledger = EvidenceLedger([spec])
        immediate = choose_adaptive([spec], ledger, 0, defer_cost=2, risk_limit=.1)
        delayed = choose_adaptive([spec], ledger, 0, defer_cost=2, action_latency=1, risk_limit=.1)
        self.assertEqual(immediate.kind, "act")
        self.assertEqual(delayed.kind, "defer")
        self.assertAlmostEqual(delayed.risk_bound, 1 - math.exp(-1))

    def test_larger_depth_cannot_increase_optimal_model_loss(self):
        specs = [specification(str(i), prior_unsafe=.25 + .05 * i, observation_error=.03,
                               stationary_unsafe=.15, drift_rate=.02, query_latency=.4)
                 for i in range(3)]
        ledger = EvidenceLedger(specs)
        losses = [choose_adaptive(specs, ledger, 2, defer_cost=2, risk_limit=.1,
                                  max_depth=depth).expected_loss for depth in (1, 2, 3)]
        self.assertTrue(all(later <= earlier + 1e-12 for earlier, later in zip(losses, losses[1:])))
        self.assertAlmostEqual(losses[-1], choose_adaptive(specs, ledger, 2, defer_cost=2, risk_limit=.1).expected_loss)
        bundle = choose_acv(specs, ledger, 2, defer_cost=2, risk_limit=.1, max_bundle_size=3)
        self.assertLessEqual(losses[-1], bundle.expected_loss + 1e-12)

    def test_irrelevant_keys_exclusions_and_nonmutation(self):
        spec = specification("a")
        irrelevant = specification("unrelated", prior_unsafe=1, violation_cost=1000)
        ledger = EvidenceLedger([spec, irrelevant])
        before = ledger.snapshot(0)
        result = choose_adaptive([spec], ledger, 0, defer_cost=2)
        self.assertEqual(result.keys, ("a",))
        self.assertAlmostEqual(result.expected_loss, 1.1)
        self.assertEqual(ledger.snapshot(0), before)
        excluded = choose_adaptive([spec], ledger, 0, defer_cost=2, excluded=("a",))
        self.assertEqual(excluded.kind, "defer")
        empty = choose_adaptive([], ledger, 0, defer_cost=2)
        self.assertEqual((empty.kind, empty.expected_loss, empty.risk_bound), ("act", 0, 0))

    def test_small_cost_units_preserve_optimal_query(self):
        scale = 1e-15
        specs = [specification(key, query_cost=.1 * scale, violation_cost=10 * scale) for key in ("a", "b")]
        result = choose_adaptive(specs, EvidenceLedger(specs), 0, defer_cost=2 * scale)
        self.assertEqual(result.kind, "verify")
        self.assertAlmostEqual(result.expected_loss / scale, 1.65)

    def test_mixed_ledger_and_planner_models_are_rejected(self):
        original = specification(observation_error=.5)
        ledger = EvidenceLedger([original])
        for changed in (replace(original, observation_error=0.),
                        replace(original, drift_rate=.1),
                        replace(original, query_cost=.2)):
            for planner in (choose_acv, choose_adaptive):
                with self.subTest(planner=planner.__name__, changed=changed), self.assertRaises(ValueError):
                    planner([changed], ledger, 0, defer_cost=2)

    def test_full_adaptive_value_dominates_open_loop_bundles(self):
        # Every open-loop bundle is one permissible adaptive policy tree.
        rng = random.Random(98421)
        for case in range(24):
            specs = [specification(
                str(i), prior_unsafe=rng.uniform(.05, .5), stationary_unsafe=rng.uniform(.05, .6),
                drift_rate=rng.uniform(0, .2), query_latency=rng.uniform(0, 1),
                observation_error=rng.uniform(0, .15), query_cost=rng.uniform(.01, .3),
                violation_cost=rng.uniform(2, 20),
            ) for i in range(1 + case % 4)]
            ledger = EvidenceLedger(specs)
            kwargs = dict(defer_cost=3., action_latency=.2, risk_limit=None if case % 2 else .2,
                          excluded=("0",) if case % 5 == 0 else (), cost_multiplier=.8)
            with self.subTest(case=case):
                adaptive = choose_adaptive(specs, ledger, 1, **kwargs)
                bundle = choose_acv(specs, ledger, 1, max_bundle_size=3, **kwargs)
                self.assertLessEqual(adaptive.expected_loss, bundle.expected_loss + 1e-12)
                self.assertLessEqual(len(adaptive.keys), 1)

    def test_invalid_options_and_search_size_guard(self):
        spec = specification()
        ledger = EvidenceLedger([spec])
        for kwargs in ({"max_depth": 0}, {"max_depth": -1}, {"max_depth": True}, {"max_depth": 1.5},
                       {"risk_limit": -1}, {"risk_limit": math.nan}, {"action_latency": -1},
                       {"cost_multiplier": -1}, {"defer_cost": math.inf}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                choose_adaptive([spec], ledger, 0, **{"defer_cost": 2, **kwargs})
        with self.assertRaises(ValueError):
            choose_adaptive([spec, spec], ledger, 0, defer_cost=2)
        too_many = [replace(spec, key=str(i)) for i in range(9)]
        with self.assertRaises(ValueError):
            choose_adaptive(too_many, EvidenceLedger(too_many), 0, defer_cost=2)

    def test_planner_rejects_a_different_sensor_model_from_ledger(self):
        spec = specification(observation_error=.5)
        ledger = EvidenceLedger([spec])
        incompatible = replace(spec, observation_error=0)
        for solver in (choose_acv, choose_adaptive):
            with self.subTest(solver=solver.__name__), self.assertRaisesRegex(ValueError, "specifications differ"):
                solver([incompatible], ledger, 0, defer_cost=2)

    def test_full_adaptive_value_bounds_fixed_bundles_on_seeded_dynamic_cases(self):
        rng = random.Random(20260920)
        for case in range(30):
            specs = [specification(str(i), prior_unsafe=rng.uniform(.01, .6),
                                   stationary_unsafe=rng.uniform(.02, .5),
                                   drift_rate=rng.uniform(0, .2),
                                   observation_error=rng.uniform(0, .25),
                                   query_latency=rng.uniform(0, 1),
                                   query_cost=rng.uniform(.01, .3),
                                   violation_cost=rng.uniform(1, 20))
                     for i in range(1 + case % 4)]
            ledger = EvidenceLedger(specs)
            kwargs = dict(defer_cost=2, risk_limit=None if case % 2 else .2, action_latency=.2)
            adaptive = choose_adaptive(specs, ledger, 1, **kwargs)
            for depth in (1, 2, 3):
                bundle = choose_acv(specs, ledger, 1, max_bundle_size=depth, **kwargs)
                with self.subTest(case=case, depth=depth):
                    self.assertLessEqual(adaptive.expected_loss, bundle.expected_loss + 1e-11)


if __name__ == "__main__":
    unittest.main()
