import math
import unittest

from acv.core import predict_probability
from acv.simulator import HiddenWorld, POLICIES, Scenario, run_episode


class SimulatorTests(unittest.TestCase):
    def test_matched_seed_reproduction_and_isolation(self):
        config = Scenario("repeat", horizon=12)
        first = run_episode(config, 73, "acv", trace=True)
        run_episode(config, 81, "random")
        self.assertEqual(first, run_episode(config, 73, "acv", trace=True))
        self.assertNotEqual(first["trace"], run_episode(config, 74, "acv", trace=True)["trace"])

    def test_all_policies_obey_accounting_and_query_budget(self):
        config = Scenario("accounting", family="invoices", horizon=12)
        for policy in POLICIES:
            with self.subTest(policy=policy):
                row = run_episode(config, 42, policy, trace=True)
                self.assertEqual(row["safe_acts"] + row["unsafe_acts"], row["acts"])
                self.assertEqual(row["safe_acts"] + row["unsafe_acts"] + row["missed_safe"] + row["correct_deferrals"], 12)
                self.assertLessEqual(row["queries"], 12 * 4)
                self.assertAlmostEqual(row["realized_loss"], row["harm"] + row["query_cost"] + 2 * row["missed_safe"])
                self.assertAlmostEqual(row["objective_loss"], row["harm"] + row["query_cost"] + 2 * (12-row["acts"]))
                for item in row["trace"]:
                    keys = [q["key"] for q in item["checks"]]
                    self.assertEqual(len(keys), len(set(keys)))
                    self.assertLess(item["commit_time"] - item["start"], config.slot_length)
                    if policy in ("acv", "acv_one", "acv_three", "acv_no_cost", "acv_no_drift") and item["act"]:
                        self.assertLessEqual(item["risk_bound"], config.risk_limit + 1e-12)

    def test_oracle_and_never_act_reveal_abstention_tradeoff(self):
        config = Scenario("negative_control", horizon=30)
        oracle = run_episode(config, 9, "oracle")
        reject = run_episode(config, 9, "never_act")
        self.assertEqual(oracle["unsafe_acts"], 0)
        self.assertEqual(oracle["missed_safe"], 0)
        self.assertEqual(oracle["queries"], 0)
        self.assertGreater(oracle["safe_acts"], 0)
        self.assertEqual(reject["unsafe_acts"], 0)
        self.assertEqual(reject["safe_acts"], 0)
        self.assertGreater(reject["missed_safe"], 0)

    def test_always_queries_all_relevant_facts(self):
        row = run_episode(Scenario("always", family="invoices", horizon=13), 1, "always_verify")
        self.assertEqual(row["queries"], 52)

    def test_shortcircuit_baseline_and_oracle_calibration(self):
        scenario = Scenario("baseline", horizon=40)
        exhaustive = run_episode(scenario, 5, "always_verify")
        strong = run_episode(scenario, 5, "refresh_shortcircuit")
        self.assertLess(strong["queries"], exhaustive["queries"])
        self.assertEqual(run_episode(scenario, 5, "oracle")["brier"], 0.)

    def test_same_hidden_paths_do_not_depend_on_read_order(self):
        config = Scenario("coupling", horizon=10)
        a, b = HiddenWorld(config, 7), HiddenWorld(config, 7)
        keys = list(a.specs)
        for key in reversed(keys):
            b.observation(key, 29., 3)
        for key in keys:
            self.assertEqual(a.observation(key, 29., 3), b.observation(key, 29., 3))
            self.assertEqual(a.events[key], b.events[key])

    def test_generator_matches_transition_marginal(self):
        config = Scenario("marginal", horizon=1, drift_scale=10., assumed_drift_scale=10.)
        draws = [HiddenWorld(config, seed).unsafe("0:extension", 12.) for seed in range(2000)]
        expected = predict_probability(.06, 12., .12, .06)
        # Six standard errors: a distribution test, not one trajectory mirroring code.
        tolerance = 6 * math.sqrt(expected * (1-expected) / len(draws))
        self.assertLess(abs(sum(draws)/len(draws) - expected), tolerance)

    def test_no_drift_ablation_has_frozen_between_read_predictions(self):
        config = Scenario("ablation", horizon=20)
        row = run_episode(config, 8, "acv_no_drift", trace=True)
        # Static model remains finite and calibrations describe the same beliefs used by its gate.
        for item in row["trace"]:
            self.assertAlmostEqual(item["risk_bound"], min(1., sum(item["p_unsafe"].values())))
        self.assertTrue(math.isfinite(row["brier"]))

    def test_invalid_configuration_rejected(self):
        for kwargs in ({"horizon": 0}, {"sensor_error": math.nan}, {"family": "unknown"},
                       {"slot_length": 1.}, {"risk_limit": -1.}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Scenario("bad", **kwargs)


if __name__ == "__main__":
    unittest.main()
