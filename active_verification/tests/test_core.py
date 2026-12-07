"""Deterministic checks of inference, timing, loss, and query selection."""

from dataclasses import replace
import json
import math
import unittest

from acv import ConstraintSpec, EvidenceLedger, choose_acv, posterior_probability, predict_probability


def make_spec(key="a", **changes):
    defaults = dict(
        key=key, source="test", violation_cost=10.0, prior_unsafe=0.5,
        stationary_unsafe=0.5, drift_rate=0.0, observation_error=0.0,
        query_cost=0.1, query_latency=0.0,
    )
    defaults.update(changes)
    return ConstraintSpec(**defaults)


class ProbabilityTests(unittest.TestCase):
    def test_bayes_update_both_outcomes(self):
        self.assertAlmostEqual(posterior_probability(0.2, True, 0.1), 9 / 13)
        self.assertAlmostEqual(posterior_probability(0.2, False, 0.1), 1 / 37)

    def test_perfect_and_uninformative_sensors(self):
        self.assertEqual(posterior_probability(0.2, True, 0.0), 1.0)
        self.assertEqual(posterior_probability(0.2, False, 0.0), 0.0)
        self.assertEqual(posterior_probability(0.2, True, 0.5), 0.2)
        self.assertEqual(posterior_probability(0.2, False, 0.5), 0.2)
        self.assertEqual(posterior_probability(0.2, False, 1.0), 1.0)
        with self.assertRaises(ValueError):
            posterior_probability(0.0, True, 0.0)

    def test_transition_equation_and_semigroup(self):
        expected = 0.3 + 0.5 * math.exp(-1)
        self.assertAlmostEqual(predict_probability(0.8, 0.5, 0.3, 2), expected)
        first = predict_probability(0.8, 0.2, 0.3, 2)
        self.assertAlmostEqual(predict_probability(first, 0.3, 0.3, 2), expected)
        self.assertEqual(predict_probability(0.8, 100, 0.3, 0), 0.8)
        self.assertEqual(predict_probability(0.8, 0, 0.3, 2), 0.8)

    def test_invalid_inputs_are_rejected(self):
        for bad in (float("nan"), float("inf"), -0.1, 1.1, True):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                posterior_probability(bad, True, 0.1)
        with self.assertRaises(ValueError):
            predict_probability(0.2, -1, 0.3, 0.1)
        with self.assertRaises(ValueError):
            posterior_probability(0.2, 1, 0.1)


class SpecificationTests(unittest.TestCase):
    def test_invalid_specification(self):
        for field, value in (
            ("violation_cost", 0), ("violation_cost", -1), ("violation_cost", float("inf")),
            ("prior_unsafe", 1.1), ("stationary_unsafe", -0.1),
            ("drift_rate", -1), ("drift_rate", float("nan")),
            ("observation_error", 2), ("query_cost", -1),
            ("query_latency", float("inf")), ("key", ""), ("source", ""),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                make_spec(**{field: value})
        with self.assertRaises(ValueError):
            EvidenceLedger([make_spec(), make_spec()])


class LedgerTests(unittest.TestCase):
    def test_noisy_observation_uses_time_adjusted_prior(self):
        spec = make_spec(prior_unsafe=0.1, stationary_unsafe=0.6, drift_rate=0.4, observation_error=0.1)
        ledger = EvidenceLedger([spec])
        prior = predict_probability(0.1, 3, 0.6, 0.4)
        ledger.observe("a", False, 3, "source revision 7")
        self.assertAlmostEqual(ledger.probability("a", 3), posterior_probability(prior, False, 0.1))
        snap = ledger.snapshot(3)["a"]
        self.assertEqual(snap["last_observed_at"], 3)
        self.assertIs(snap["last_observed_unsafe"], False)
        self.assertEqual(snap["provenance"], "source revision 7")
        projected = ledger.snapshot(4)["a"]
        self.assertEqual(projected["belief_time"], 3)
        self.assertEqual(projected["projection_time"], 4)
        self.assertEqual(projected["observed_p_unsafe"], ledger.probability("a", 3))
        self.assertNotEqual(projected["observed_p_unsafe"], projected["p_unsafe"])
        json.dumps(ledger.snapshot(4), allow_nan=False)

    def test_exact_event_drifts_and_invalidation_restores_prior(self):
        spec = make_spec(prior_unsafe=0.2, stationary_unsafe=0.6, drift_rate=0.2)
        ledger = EvidenceLedger([spec])
        ledger.set_exact("a", False, 2, "transaction committed")
        self.assertEqual(ledger.probability("a", 2), 0)
        self.assertGreater(ledger.probability("a", 3), 0)
        ledger.invalidate("a", 3, "source revision changed")
        self.assertEqual(ledger.probability("a", 3), 0.2)
        self.assertIsNone(ledger.snapshot(3)["a"]["last_observed_at"])
        self.assertEqual(ledger.snapshot(3)["a"]["provenance"], "source revision changed")

    def test_time_guards_and_nonmutating_projection(self):
        ledger = EvidenceLedger([make_spec("a"), make_spec("b")])
        ledger.probability("a", 100)
        ledger.observe("a", False, 2)
        for action in (
            lambda: ledger.probability("a", 1),
            lambda: ledger.observe("b", True, 1),
            lambda: ledger.set_exact("b", True, 1),
            lambda: ledger.invalidate("b", 1, "old event"),
            lambda: ledger.snapshot(1),
            lambda: ledger.probability("b", float("nan")),
        ):
            with self.assertRaises(ValueError):
                action()
        with self.assertRaises(KeyError):
            ledger.probability("unknown", 2)

    def test_impossible_measurement_is_atomic(self):
        ledger = EvidenceLedger([make_spec(prior_unsafe=0.0)])
        before = ledger.snapshot(0)
        with self.assertRaises(ValueError):
            ledger.observe("a", True, 3, "impossible")
        self.assertEqual(ledger.snapshot(0), before)


class PlannerTests(unittest.TestCase):
    def test_informative_query_is_selected(self):
        spec = make_spec()
        ledger = EvidenceLedger([spec])
        before = ledger.snapshot(0)
        result = choose_acv([spec], ledger, 0, defer_cost=2)
        self.assertEqual(result.kind, "verify")
        self.assertEqual(result.keys, ("a",))
        self.assertAlmostEqual(result.expected_loss, 1.1)
        self.assertAlmostEqual(result.voi, 0.9)
        self.assertEqual(result.risk_bound, 0.5)
        self.assertEqual(ledger.snapshot(0), before)

    def test_negative_voi_and_excluded_queries(self):
        spec = make_spec(prior_unsafe=0.01, violation_cost=1, query_cost=1)
        decision = choose_acv([spec], EvidenceLedger([spec]), 0, defer_cost=10)
        self.assertEqual(decision.kind, "act")
        self.assertAlmostEqual(decision.expected_loss, 0.01)
        self.assertEqual(decision.voi, 0)
        spec = make_spec()
        decision = choose_acv([spec], EvidenceLedger([spec]), 0, defer_cost=2, excluded=["a"])
        self.assertEqual(decision.kind, "defer")

    def test_small_cost_units_preserve_query_decision(self):
        scale = 1e-15
        spec = make_spec(violation_cost=10 * scale, query_cost=0.1 * scale)
        decision = choose_acv([spec], EvidenceLedger([spec]), 0, defer_cost=2 * scale)
        self.assertEqual(decision.kind, "verify")
        self.assertAlmostEqual(decision.expected_loss / scale, 1.1)

    def test_probability_cap_forces_deferral(self):
        spec = make_spec(prior_unsafe=0.2, violation_cost=1, query_cost=100)
        decision = choose_acv([spec], EvidenceLedger([spec]), 0, defer_cost=0.9, risk_limit=0.1)
        self.assertEqual(decision.kind, "defer")
        self.assertAlmostEqual(decision.expected_loss, 0.9)
        self.assertAlmostEqual(decision.risk_bound, 0.2)
        cheap = replace(spec, query_cost=0.01)
        decision = choose_acv([cheap], EvidenceLedger([cheap]), 0, defer_cost=0.9, risk_limit=0.1)
        self.assertEqual(decision.kind, "verify")
        self.assertAlmostEqual(decision.expected_loss, 0.19)

    def test_irrelevant_constraints_are_not_charged(self):
        relevant = make_spec(prior_unsafe=0.01, violation_cost=1, query_cost=100)
        unrelated = make_spec("other", prior_unsafe=1, violation_cost=1000)
        ledger = EvidenceLedger([relevant, unrelated])
        result = choose_acv([relevant], ledger, 0, defer_cost=1, risk_limit=0.1)
        self.assertEqual(result.kind, "act")
        self.assertAlmostEqual(result.expected_loss, 0.01)
        self.assertAlmostEqual(result.risk_bound, 0.01)
        empty = choose_acv([], ledger, 0, defer_cost=1)
        self.assertEqual((empty.kind, empty.expected_loss, empty.risk_bound), ("act", 0, 0))

    def test_complementary_queries_need_bundle_lookahead(self):
        specs = [make_spec("a"), make_spec("b")]
        ledger = EvidenceLedger(specs)
        single = choose_acv(specs, ledger, 0, defer_cost=2)
        joint = choose_acv(specs, ledger, 0, defer_cost=2, max_bundle_size=2)
        self.assertEqual(single.kind, "defer")
        self.assertEqual(joint.keys, ("a", "b"))
        self.assertAlmostEqual(joint.expected_loss, 1.7)
        self.assertAlmostEqual(joint.voi, 0.3)

    def test_action_latency_and_no_staleness_ablation(self):
        spec = make_spec(prior_unsafe=0, stationary_unsafe=1, drift_rate=1, query_cost=100)
        ledger = EvidenceLedger([spec])
        result = choose_acv([spec], ledger, 0, defer_cost=2, action_latency=1)
        self.assertEqual(result.kind, "defer")
        self.assertAlmostEqual(result.risk_bound, 1 - math.exp(-1))
        frozen = choose_acv([spec], ledger, 10, defer_cost=2, action_latency=1, use_drift=False)
        self.assertEqual(frozen.kind, "act")
        self.assertEqual(frozen.expected_loss, 0)

    def test_query_latency_erodes_other_evidence(self):
        queried = make_spec("a", query_latency=1)
        stable = make_spec("b", prior_unsafe=0, stationary_unsafe=1, drift_rate=0, query_cost=100)
        changing = replace(stable, drift_rate=10)
        stable_decision = choose_acv([queried, stable], EvidenceLedger([queried, stable]), 0, defer_cost=2)
        changing_decision = choose_acv([queried, changing], EvidenceLedger([queried, changing]), 0, defer_cost=2)
        self.assertEqual(stable_decision.kind, "verify")
        self.assertEqual(changing_decision.kind, "defer")

    def test_sequential_bundle_accounts_for_measurement_order(self):
        # Both measurements are needed. Reading the changing constraint last
        # preserves useful evidence; reading it first makes it stale by action.
        changing = make_spec("changing", stationary_unsafe=1, drift_rate=0.8, query_latency=0)
        stable = make_spec("stable", query_latency=1)
        specs = [changing, stable]
        result = choose_acv(specs, EvidenceLedger(specs), 0, defer_cost=2, max_bundle_size=2)
        self.assertEqual(result.kind, "verify")
        self.assertEqual(result.keys, ("stable", "changing"))
        self.assertAlmostEqual(result.expected_loss, 2.2 - 0.5 * math.exp(-0.8))

    def test_uncertain_sensor_integrates_branch_probabilities(self):
        spec = make_spec(observation_error=0.1)
        result = choose_acv([spec], EvidenceLedger([spec]), 0, defer_cost=2)
        # A safe reading leaves loss=1, an unsafe reading causes deferral=2.
        self.assertEqual(result.kind, "verify")
        self.assertAlmostEqual(result.expected_loss, 0.1 + 0.5 * 1 + 0.5 * 2)

    def test_invalid_planner_arguments(self):
        spec = make_spec()
        ledger = EvidenceLedger([spec])
        for kwargs in (
            {"max_bundle_size": 0}, {"max_bundle_size": 4}, {"max_bundle_size": True},
            {"risk_limit": -1}, {"risk_limit": float("nan")},
            {"action_latency": -1}, {"cost_multiplier": -1}, {"defer_cost": float("inf")},
        ):
            options = {"defer_cost": 2, **kwargs}
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                choose_acv([spec], ledger, 0, **options)
        with self.assertRaises(ValueError):
            choose_acv([spec, spec], ledger, 0, defer_cost=2)


if __name__ == "__main__":
    unittest.main()
