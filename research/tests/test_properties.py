"""Seeded property tests over random task graphs, and a golden regression check on the simulator.

    cd research && PYTHONPATH=.:../OSWorld uv run --project ../OSWorld python -m unittest tests/test_properties.py
    UPDATE_GOLDEN=1 ... python -m unittest tests/test_properties.py   # after an intended simulator change
"""
import json
import os
import random
import unittest

from constraint_closure.sim.experiments import run_policies
from constraint_closure.bench.scenarios import SCENARIOS
from constraint_closure.sim.simulator import SimConfig
from constraint_closure.sim.synthetic import random_task
from constraint_closure.closure import CLOSURE_POLICIES, POLICIES, ClosureLedger, build_schedule
from constraint_closure.graph import VERIFY, build_precedence, closure_objective, closure_points, is_valid_order, perturb
from constraint_closure.optimizer import RULES, closure_first, optimal_order, planner_order

GOLDEN = os.path.join(os.path.dirname(__file__), "golden_sim.json")
N_GRAPHS = 150


def graphs(n=N_GRAPHS, seed=0):
    rng = random.Random(seed)
    for i in range(n):
        g = random_task(rng.randint(5, 12), rng.randint(1, 5), random.Random(seed * 10_000 + i),
                        mid_commits=rng.randint(0, 2))
        if rng.random() < 0.3:  # also exercise wrong (LLM-like) graphs
            g = perturb(g, 0.2, 0.1, random.Random(i))
        yield i, g


class OptimizerProperties(unittest.TestCase):
    def test_orders_are_legal_and_optimal_is_a_lower_bound(self):
        for i, g in graphs():
            preds = build_precedence(g).preds
            opt = closure_objective(optimal_order(g, preds), g)
            planner = planner_order(g, preds)
            self.assertTrue(is_valid_order(planner, preds), i)
            self.assertGreaterEqual(closure_objective(planner, g) + 1e-9, opt, i)
            vals = {}
            for r in RULES:
                order = closure_first(g, preds, r)
                self.assertTrue(is_valid_order(order, preds), (i, r))
                self.assertEqual(sorted(order), sorted(g.action_ids()), (i, r))
                vals[r] = closure_objective(order, g)
                self.assertGreaterEqual(vals[r] + 1e-9, opt, (i, r))
            self.assertLessEqual(vals["ratio_ls"], vals["ratio"] + 1e-9, i)  # local search never hurts


class ScheduleProperties(unittest.TestCase):
    def test_every_policy_schedules_each_action_once_and_closure_verifies_after_last_writer(self):
        for i, g in graphs(60):
            for p in POLICIES:
                s = build_schedule(g, p)
                acts = [x.id for x in s.steps if x.kind != VERIFY]
                self.assertEqual(acts, s.order, (i, p))
                self.assertEqual(sorted(acts), sorted(g.action_ids()), (i, p))
                if p not in CLOSURE_POLICIES:
                    continue
                pos = {x.id: k for k, x in enumerate(s.steps)}
                K = closure_points(s.order, g)
                for c in g.constraint_ids():
                    v = pos[f"V:{c}"]
                    if K[c]:
                        self.assertGreater(v, pos[s.order[K[c] - 1]], (i, p, c))
                    for k in s.required_for[c]:  # verified before every gated irreversible action
                        self.assertLess(v, pos[k], (i, p, c, k))


class LedgerProperties(unittest.TestCase):
    def test_random_executions_respect_the_invariants(self):
        """Drive the ledger with random legal and illegal calls; check R_c, deferral, gates, completion."""
        for i, g in graphs(80):
            sched = build_schedule(g, "closurefirst")
            led = ClosureLedger(g, sched)
            rng = random.Random(i)
            for step in sched.steps:
                if rng.random() < 0.3:  # premature check of a random constraint
                    c = rng.choice(g.constraint_ids())
                    pending = led.pending_writers(c)
                    reply = led.verify(c, True)
                    self.assertEqual(reply.startswith("DEFERRED"), bool(pending), (i, c))
                if step.kind == VERIFY:
                    self.assertEqual(led.remaining(step.verifies), 0, (i, step.id))
                    led.verify(step.verifies, rng.random() < 0.9)
                    if led.verdict[step.verifies] is False:
                        led.verify(step.verifies, True)  # pretend it was fixed
                    continue
                if step.kind == "commit":
                    gated = [c for c, ks in sched.required_for.items() if step.id in ks]
                    reply = led.request_commit(step.id)
                    self.assertEqual(reply.startswith("APPROVED"), all(led.verdict[c] is True for c in gated), (i, step.id))
                reply = led.start_step(step.id, force_reopen=True)
                self.assertFalse(reply.startswith("ERROR"), (i, reply))
                led.finish_step(step.id)
                for c in g.constraint_ids():
                    self.assertEqual(led.remaining(c), len([w for w in led.writers(c) if w not in led.done]))
            self.assertEqual(led.completion_gate(), [c for c in g.constraint_ids() if led.verdict[c] is not True], i)
            self.assertEqual(led.completion_gate(), [], i)  # following the schedule verifies everything


def golden_run() -> dict:
    tasks = list(SCENARIOS.values()) + [random_task(16, 4, random.Random(s)) for s in range(10)]
    pols = ["none", "closurefirst", "closurefirst+prog4+checks2"]
    out = {}
    for label, cfg in (("default", SimConfig()), ("corr", SimConfig(p_miss=0.2, miss_corr=0.5))):
        res = run_policies(tasks, pols, cfg, seed=0, reps=5)
        out[label] = {p: {k: round(v, 6) for k, v in a.items()} for p, a in res.items()}
    return out


class GoldenRegression(unittest.TestCase):
    def test_simulator_numbers_unchanged(self):
        got = golden_run()
        if os.environ.get("UPDATE_GOLDEN") or not os.path.exists(GOLDEN):
            with open(GOLDEN, "w") as f:
                json.dump(got, f, indent=1, sort_keys=True)
            self.skipTest(f"wrote {GOLDEN}")
        with open(GOLDEN) as f:
            want = json.load(f)
        self.assertEqual(got, want,
                         "simulator output changed; if intended, rerun with UPDATE_GOLDEN=1")


if __name__ == "__main__":
    unittest.main()
