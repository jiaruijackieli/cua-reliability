import io
import itertools
import json
import random
import types
from statistics import mean
import unittest
from unittest import mock

from PIL import Image

from constraint_closure import OpenClosureAgent
from constraint_closure.bench.graphgen_eval import score
from constraint_closure.bench.scenarios import SCENARIOS
from constraint_closure.sim.simulator import SimConfig, simulate
from constraint_closure.sim.synthetic import random_task
from constraint_closure.closure import POLICIES, ClosureLedger, build_schedule
from constraint_closure.graph import (COMMIT, NAVIGATE, Action, Constraint, TaskGraph, build_precedence,
                                                closure_objective, closure_points, is_valid_order, perturb)
from constraint_closure.optimizer import RULES, closure_first, optimal_order, planner_order
from constraint_closure.sim.experiments import variant_cfg
from constraint_closure.open_agent import extract_ledger_calls
from constraint_closure.planner import (ClaudeClient, OpenAICompatClient, apply_review, complete, generate_graph, merge_graphs,
                                        parse_graph, parse_plan)
from constraint_closure.prompts import NOOP_COMMAND


def ids(schedule):
    return [s.id for s in schedule.steps]


def budget_email():
    """The proposal's example: edit spreadsheet, keep total < $10,000, export PDF, email Alice."""
    return SCENARIOS["budget_email"].copy()


def brute_force_optimum(graph: TaskGraph) -> float:
    preds = build_precedence(graph).preds
    return min(closure_objective(list(p), graph) for p in itertools.permutations(graph.action_ids())
               if is_valid_order(list(p), preds))


class GraphTest(unittest.TestCase):
    def test_closure_points_and_objective(self):
        g = budget_email()
        order = g.action_ids()
        self.assertEqual(closure_points(order, g), {"C1": 4, "C2": 7, "C3": 8})
        self.assertEqual(closure_objective(order, g), 3 * 4 + 2 * 7 + 3 * 8)

    def test_constraint_nothing_changes_closes_at_zero(self):
        g = TaskGraph([Constraint("C1")], [Action("A1", kind=NAVIGATE)])
        self.assertEqual(closure_points(["A1"], g), {"C1": 0})

    def test_commit_gate_adds_writer_edges_and_drops_impossible_gates(self):
        g = TaskGraph(
            [Constraint("C1", required_for=["A2"]), Constraint("C2", required_for=["A2"]),
             Constraint("C3", required_for=["A1"])],
            [Action("A1", affects=["C1"]), Action("A2", kind=COMMIT, affects=["C2"]),
             Action("A3", requires=["A2"], affects=["C1"])])
        prec = build_precedence(g)
        self.assertEqual(prec.required_for["C2"], [])  # A2 produces C2 itself
        self.assertEqual(prec.required_for["C1"], [])  # A3 changes C1 but must follow A2
        self.assertEqual(prec.required_for["C3"], [])  # A1 is not irreversible
        self.assertEqual(len(prec.warnings), 3)

    def test_prerequisite_cycle_is_broken(self):
        g = TaskGraph([], [Action("A1", requires=["A2"]), Action("A2", requires=["A1"])])
        prec = build_precedence(g)
        self.assertTrue(is_valid_order(planner_order(g, prec.preds), prec.preds))
        self.assertTrue(any("cycle" in w for w in prec.warnings))

    def test_perturb_rates(self):
        g = random_task(40, 6, random.Random(1))
        self.assertEqual(perturb(g, 0, 0, random.Random(0)).edges(), g.edges())
        self.assertEqual(perturb(g, 1.0, 0, random.Random(0)).edges(), set())
        self.assertGreater(len(perturb(g, 0, 0.5, random.Random(0)).edges()), len(g.edges()))


class OptimizerTest(unittest.TestCase):
    def test_closurefirst_closes_recipient_early_in_proposal_example(self):
        g = budget_email()
        preds = build_precedence(g).preds
        order = closure_first(g, preds, "ratio_ls")
        self.assertEqual(order[:2], ["A6", "A8"])  # open email, enter Alice: C3 closes at position 2
        self.assertEqual(closure_objective(order, g), 40)
        self.assertLess(closure_objective(order, g), closure_objective(planner_order(g, preds), g))

    def test_optimal_matches_brute_force(self):
        for seed in range(25):
            g = random_task(7, 3, random.Random(seed))
            preds = build_precedence(g).preds
            opt = optimal_order(g, preds)
            self.assertTrue(is_valid_order(opt, preds))
            self.assertEqual(closure_objective(opt, g), brute_force_optimum(g), f"seed {seed}")

    def test_every_rule_is_legal_and_no_better_than_optimal(self):
        for seed in range(30):
            g = random_task(12, 4, random.Random(100 + seed))
            preds = build_precedence(g).preds
            opt = closure_objective(optimal_order(g, preds), g)
            for rule in RULES:
                order = closure_first(g, preds, rule)
                self.assertTrue(is_valid_order(order, preds))
                self.assertGreaterEqual(closure_objective(order, g), opt - 1e-9)

    def test_ratio_ls_is_optimal_on_scenarios(self):
        for name, g in SCENARIOS.items():
            preds = build_precedence(g).preds
            self.assertEqual(closure_objective(closure_first(g, preds, "ratio_ls"), g),
                             closure_objective(optimal_order(g, preds), g), name)

    def test_free_actions_go_last(self):
        g = TaskGraph([Constraint("C1")], [Action("A1", kind=NAVIGATE), Action("A2", affects=["C1"])])
        self.assertEqual(closure_first(g, build_precedence(g).preds), ["A2", "A1"])


class ScheduleTest(unittest.TestCase):
    def test_verify_sits_at_closure_point(self):
        g = budget_email()
        sched = build_schedule(g, "closurefirst")
        order = ids(sched)
        self.assertEqual(sched.closure_point, {"C1": "A4", "C2": "A7", "C3": "A8"})
        for cid, last in sched.closure_point.items():
            self.assertEqual(order.index(f"V:{cid}"), order.index(last) + 1)
        self.assertEqual(order[-1], "A9")

    def test_none_keeps_planner_order_without_verification(self):
        g = budget_email()
        sched = build_schedule(g, "none")
        self.assertEqual(sched.order, g.action_ids())
        self.assertEqual(sched.objective, sched.planner_objective)
        self.assertFalse(any(s.kind == "verify" for s in sched.steps))


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.g = budget_email()
        self.ledger = ClosureLedger(self.g, build_schedule(self.g, "closurefirst"))

    def run_steps(self, *steps):
        for s in steps:
            self.ledger.start_step(s)
            self.ledger.finish_step(s)

    def test_remaining_count_and_premature_verification(self):
        L = self.ledger
        self.assertEqual(L.remaining("C1"), 3)
        self.assertTrue(L.verify("C1", True, "9450").startswith("DEFERRED"))
        self.run_steps("A1", "A2")
        self.assertEqual(L.remaining("C1"), 2)
        self.assertEqual(L.metrics["premature_verifications_rejected"], 1)

    def test_closure_verify_reopen_cycle(self):
        L = self.ledger
        self.run_steps("A1", "A2", "A3")
        L.start_step("A4")
        self.assertIn("C1 is now CLOSED", L.finish_step("A4"))
        self.assertTrue(L.verify("C1", True, "B10 = $9,450").startswith("C1 VERIFIED"))
        self.assertTrue(L.start_step("A3").startswith("REFUSED"))
        L.start_step("A3", force_reopen=True)
        self.assertEqual(L.status("C1"), "OPEN")
        self.assertEqual(L.metrics["reopened_after_verify"], 1)
        self.assertIn("C1 is now CLOSED", L.finish_step("A3"))
        self.assertEqual(L.stale_verifications(), 1)

    def test_dynamic_replanning_reopens_verified_constraint(self):
        L = self.ledger
        self.run_steps("A1", "A2", "A3", "A4")
        L.verify("C1", True, "ok")
        msg = L.apply({"op": "add_step", "description": "Change quantity", "affects": ["C1"]})
        self.assertIn("REOPEN", msg)
        new = msg.split()[1].rstrip(".")
        self.assertEqual(L.status("C1"), "VERIFIED")  # reopens when the new step starts
        L.start_step(new, force_reopen=True)
        self.assertEqual(L.status("C1"), "OPEN")
        self.assertLess(L.order.index(new), L.order.index("A9"))  # placed before the irreversible send

    def test_no_reopen_ablation_keeps_stale_verification(self):
        L = ClosureLedger(self.g, build_schedule(self.g, "closurefirst"), reopen=False)
        for s in ("A1", "A2", "A3", "A4"):
            L.start_step(s)
            L.finish_step(s)
        L.verify("C1", True, "ok")
        self.assertTrue(L.start_step("A2").startswith("Started"))
        self.assertEqual(L.status("C1"), "VERIFIED")

    def test_commit_blocked_until_required_constraints_verified(self):
        L = self.ledger
        self.assertTrue(L.request_commit("A9").startswith("BLOCKED"))
        self.run_steps("A6", "A8", "A1", "A2", "A3", "A4", "A5", "A7")
        for c in ("C1", "C2", "C3"):
            L.verify(c, True, "ok")
        self.assertTrue(L.apply({"op": "request_commit", "step_id": "A9"}).startswith("APPROVED"))
        self.assertEqual(L.completion_gate(), [])

    def test_failed_verification_and_report_change(self):
        L = self.ledger
        self.run_steps("A1", "A2", "A3", "A4")
        L.verify("C1", False, "total 10,200")
        self.assertEqual(L.status("C1"), "FAILED")
        L.start_step("A4")  # failed constraints are reworked without force
        self.assertEqual(L.status("C1"), "OPEN")
        L.finish_step("A4")
        L.verify("C1", True, "ok")
        L.apply({"op": "report_change", "affects": ["C1"]})
        self.assertEqual(L.status("C1"), "CLOSED")

    def test_baseline_ledger_accepts_any_time_verification_without_gates(self):
        L = ClosureLedger(self.g, build_schedule(self.g, "none"))
        self.assertIn("VERIFIED", L.verify("C1", True, "ok"))
        self.assertTrue(L.request_commit("A9").startswith("APPROVED"))
        self.assertEqual(L.completion_gate(), [])

    def test_bad_ops_return_errors_not_exceptions(self):
        self.assertIn("ERROR", self.ledger.apply({"op": "verify"}))
        self.assertIn("ERROR", self.ledger.apply({"op": "nope"}))
        self.assertIn("ERROR", self.ledger.apply({"op": "start_step", "step_id": "A99"}))


class SimulatorTest(unittest.TestCase):
    def test_perfect_world_succeeds_everywhere(self):
        cfg = SimConfig(p_err=0, p_miss=0, p_replan=0)
        g = random_task(14, 4, random.Random(0))
        for p in POLICIES:
            e = simulate(g, g, p, cfg, random.Random(0))
            self.assertTrue(e.success, p)
            self.assertEqual(e.actions, len(g.actions))

    def test_closure_verifies_each_constraint_once_without_errors(self):
        cfg = SimConfig(p_err=0, p_miss=0, p_replan=0)
        g = random_task(20, 5, random.Random(3))
        e = simulate(g, g, "closurefirst", cfg, random.Random(0))
        self.assertEqual(e.verifications, 5)
        self.assertEqual(e.stale_verifications, 0)

    def test_no_verification_fails_when_errors_happen(self):
        cfg = SimConfig(p_err=1.0, p_miss=0, p_replan=0)
        g = budget_email()
        self.assertFalse(simulate(g, g, "none", cfg, random.Random(0)).success)

    def test_closure_detects_errors_before_irreversible_action(self):
        cfg = SimConfig(p_err=0.3, p_miss=0, p_replan=0, budget_factor=20)
        g = budget_email()
        wins = sum(simulate(g, g, "closurefirst", cfg, random.Random(s)).success for s in range(50))
        self.assertGreater(wins, 45)


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), "white").save(buf, format="PNG")
    return buf.getvalue()


def _completion(text, finish_reason="stop"):
    message = types.SimpleNamespace(content=text)
    usage = types.SimpleNamespace(model_dump=lambda: {"prompt_tokens": 10, "completion_tokens": 5})
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message, finish_reason=finish_reason)],
                                 usage=usage)


def fake_endpoint(*texts, **kw):
    """OpenAICompatClient whose vLLM endpoint returns the given replies in order (no network)."""
    client = OpenAICompatClient(base_url="http://127.0.0.1:9/v1", **kw)
    client.client = mock.Mock()
    client.client.chat.completions.create.side_effect = [_completion(t) for t in texts]
    return client


def ledger_call(**params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function=closure_ledger>\n{body}</function>\n</tool_call>\n"


def computer_call(**params):
    body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in params.items())
    return f"<tool_call>\n<function=computer_use>\n{body}</function>\n</tool_call>\n"


def turn(action, *calls):
    return f"<think>step</think>\n<action>{action}</action>\n" + "".join(calls)


def sent_text(payload):
    return json.dumps([b.get("text", "") for m in payload["messages"] for b in m["content"] if isinstance(b, dict)])


PLAN_JSON = json.dumps({
    "constraints": [{"id": "C1", "description": "A1 = 5", "weight": 3, "check": "read A1"}],
    "actions": [{"id": "A1", "description": "Type 5 in A1", "kind": "edit"}],
})
GRAPH_JSON = json.dumps({"actions": [{"id": "A1", "requires": [], "affects": ["C1"]}]})


class PlannerParseTest(unittest.TestCase):
    def test_parse_plan_repairs(self):
        text = "```json\n" + json.dumps({
            "constraints": [{"id": "C1", "description": "x", "weight": "high", "required_for": ["A1", "A2"]}],
            "actions": [{"id": "A1", "description": "edit", "kind": "edit"},
                        {"id": "A2", "description": "save", "kind": "commit"},
                        {"id": "A3", "description": "?", "kind": "teleport"}],
        }) + "\n```"
        constraints, actions, notes = parse_plan(text)
        self.assertEqual(constraints[0].required_for, ["A2"])
        self.assertEqual(constraints[0].weight, 1.0)
        self.assertEqual(actions[2].kind, "edit")
        self.assertEqual(len(notes), 2)

    def test_parse_graph_drops_unknown_ids_and_gates_final_commit(self):
        constraints = [Constraint("C1", "total"), Constraint("C2", "sent")]
        actions = [Action("A1", "edit"), Action("A2", "send", kind=COMMIT)]
        g, notes = parse_graph(json.dumps({"actions": [
            {"id": "A1", "requires": ["A9", "A1"], "affects": ["C1", "C7"]},
            {"id": "A2", "requires": ["A1"], "affects": ["C2"]}]}), constraints, actions)
        self.assertEqual(g.actions[0].requires, [])
        self.assertEqual(g.actions[0].affects, ["C1"])
        self.assertEqual(g.constraints[0].required_for, ["A2"])
        self.assertEqual(g.constraints[1].required_for, [])  # A2 produces C2
        self.assertEqual(len(notes), 3)


class SimulatorKnobTest(unittest.TestCase):
    def run_many(self, policy, cfg, n=300, g=None):
        g = g or random_task(14, 4, random.Random(5))
        return [simulate(g, g, policy, cfg, random.Random(s)) for s in range(n)]

    def test_default_knobs_keep_the_random_stream(self):
        g = random_task(14, 4, random.Random(2))
        for p in POLICIES:
            for seed in range(20):
                a = simulate(g, g, p, SimConfig(), random.Random(seed))
                b = simulate(g, g, p, SimConfig(miss_corr=0.0, closure_checks=1, progress_every=0), random.Random(seed))
                self.assertEqual(a.row(), b.row())

    def test_second_check_helps_only_when_misses_are_independent(self):
        base = dict(p_err=0.15, p_miss=0.3, p_replan=0)
        succ = lambda **kw: mean(e.success for e in self.run_many("closurefirst", SimConfig(**base, **kw)))
        one, two = succ(), succ(closure_checks=2)
        two_corr = succ(closure_checks=2, miss_corr=1.0)
        self.assertGreater(two - one, 0.05)
        self.assertLess(abs(two_corr - one), 0.04)  # a re-check that repeats the first outcome adds nothing

    def test_progress_checks_do_not_verify_open_constraints(self):
        cfg = SimConfig(p_err=0, p_miss=0, p_replan=0, progress_every=1)
        g = random_task(20, 3, random.Random(4))
        e = simulate(g, g, "closurefirst", cfg, random.Random(0))
        self.assertTrue(e.success)
        self.assertGreater(e.progress_checks, 0)
        self.assertEqual(e.passed_verifications, 3)  # still exactly one verification per constraint
        self.assertEqual(e.verifications, 3 + e.progress_checks)

    def test_progress_checks_cut_detection_delay(self):
        cfg = SimConfig(p_err=0.1, p_miss=0, p_replan=0)
        g = random_task(40, 3, random.Random(7))
        delay = lambda c: mean(d for e in self.run_many("closurefirst", c, 150, g) for d in e.detection_delays)
        self.assertLess(delay(SimConfig(**{**cfg.__dict__, "progress_every": 2})), delay(cfg))

    def test_variant_parsing(self):
        c = variant_cfg(SimConfig(), "prog4+checks2+noreopen")
        self.assertEqual((c.progress_every, c.closure_checks, c.reopen), (4, 2, False))
        with self.assertRaises(ValueError):
            variant_cfg(SimConfig(), "bogus")


class GraphEnsembleTest(unittest.TestCase):
    def graph(self, affects, requires):
        return TaskGraph([Constraint("C1"), Constraint("C2")],
                         [Action("A1", affects=affects[0], requires=requires[0]),
                          Action("A2", affects=affects[1], requires=requires[1])], task="t")

    def test_union_vote_and_prerequisite_majority(self):
        gs = [self.graph([["C1"], []], [[], ["A1"]]), self.graph([["C1", "C2"], ["C2"]], [[], ["A1"]]),
              self.graph([[], ["C2"]], [[], []])]
        union = merge_graphs(gs, 1)
        self.assertEqual([a.affects for a in union.actions], [["C1", "C2"], ["C2"]])
        self.assertEqual(union.actions[1].requires, ["A1"])  # 2 of 3 samples
        vote = merge_graphs(gs, 2)
        self.assertEqual([a.affects for a in vote.actions], [["C1"], ["C2"]])
        self.assertEqual(merge_graphs(gs[1:], 1).actions[1].requires, [])  # 1 of 2 is not a majority

    def test_review_only_adds_known_edges_and_skips_commits(self):
        g = self.graph([["C1"], []], [[], []])
        g.actions[1].kind = COMMIT
        out, added = apply_review(json.dumps({"add": [{"id": "A1", "affects": ["C2", "C9", "C1"]},
                                                      {"id": "A2", "affects": ["C1"]}, {"id": "A7", "affects": ["C1"]}]}), g)
        self.assertEqual(added, [("A1", "C2")])
        self.assertEqual(out.actions[0].affects, ["C1", "C2"])
        self.assertEqual(g.actions[0].affects, ["C1"])  # input untouched

    def test_generate_graph_samples_and_review(self):
        constraints = [Constraint("C1", "total"), Constraint("C2", "pdf")]
        actions = [Action("A1", "edit"), Action("A2", "export"), Action("A3", "send", kind=COMMIT)]
        g1 = {"actions": [{"id": "A1", "affects": ["C1"]}, {"id": "A2", "requires": ["A1"], "affects": ["C2"]},
                          {"id": "A3", "requires": ["A2"]}]}
        g2 = {"actions": [{"id": "A1", "affects": ["C1"]}, {"id": "A2", "requires": ["A1"], "affects": ["C2"]},
                          {"id": "A3", "requires": ["A2"]}]}
        review = {"add": [{"id": "A1", "affects": ["C2"]}]}
        client = fake_endpoint(*(json.dumps(x) for x in (g1, g2, review)))
        g, notes, _ = generate_graph(client, "m", "task", constraints, actions, samples=2, review=True)
        self.assertEqual(g.by_id()["A1"].affects, ["C1", "C2"])
        self.assertEqual(g.by_id()["A2"].requires, ["A1"])
        self.assertEqual(constraints[0].required_for, ["A3"])  # final-commit gating reaches the caller's constraints
        self.assertIs(g.constraints, constraints)
        self.assertTrue(any("review added" in n for n in notes))


class LedgerLearningTest(unittest.TestCase):
    def ledger(self):
        g = TaskGraph([Constraint("C1"), Constraint("C2")],
                      [Action("A1", affects=["C1"]), Action("A2", affects=["C2"]), Action("A3", affects=["C2"])])
        return ClosureLedger(g, build_schedule(g, "closurefirst"))

    def test_failure_after_verification_learns_writers(self):
        led = self.ledger()
        led.start_step("A1"); led.finish_step("A1")
        led.verify("C1", True)
        led.start_step("A2"); led.finish_step("A2")
        reply = led.verify("C1", False, "value changed")
        self.assertIn("Likely culprits", reply)
        self.assertIn("C1", led.steps["A2"].affects)
        self.assertNotIn("C1", led.steps["A3"].affects)  # not finished since the verification
        self.assertEqual(led.metrics["learned_edges"], 1)
        # The learned writer now reopens C1 when it is redone
        led.verify("C1", True)
        led.start_step("A2", force_reopen=True)
        self.assertEqual(led.status("C1"), "OPEN")

    def test_report_change_during_step_learns_edge(self):
        led = self.ledger()
        led.start_step("A2")
        led.report_change(["C1"], "the edit also touched the total")
        self.assertIn("C1", led.steps["A2"].affects)
        self.assertEqual(led.remaining("C1"), 2)  # A1 and the active A2

    def test_first_failure_learns_nothing(self):
        led = self.ledger()
        led.start_step("A1"); led.finish_step("A1")
        led.verify("C1", False)
        self.assertEqual(led.metrics["learned_edges"], 0)


class OpenAICompatClientTest(unittest.TestCase):
    def test_thinking_is_stripped_and_budgeted(self):
        client = fake_endpoint('<think>maybe {"x": 1}</think>\n{"ok": true}', thinking_tokens=100)
        self.assertEqual(complete(client, "Qwen3.8-27B", "sys", "hi", 50), '\n{"ok": true}')
        kw = client.client.chat.completions.create.call_args.kwargs
        self.assertEqual(kw["max_tokens"], 150)
        self.assertNotIn("seed", kw)  # graph samples must differ
        self.assertTrue(kw["extra_body"]["chat_template_kwargs"]["enable_thinking"])

    def test_truncated_reply_raises_so_the_planner_retries(self):
        client = fake_endpoint()
        client.client.chat.completions.create.side_effect = [_completion("<think>...", "length")]
        with self.assertRaises(RuntimeError):
            complete(client, "m", "sys", "hi")

    def test_image_blocks_become_data_urls(self):
        client = fake_endpoint("{}", enable_thinking=False)
        img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
        complete(client, "m", "sys", [img, {"type": "text", "text": "t"}])
        user = client.client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertEqual(user[0], {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}})
        self.assertEqual(client.client.chat.completions.create.call_args.kwargs["max_tokens"], 4096)


class ClaudeClientTest(unittest.TestCase):
    def fake(self, stop_reason="end_turn"):
        resp = types.SimpleNamespace(stop_reason=stop_reason, content=[types.SimpleNamespace(type="text", text="{}")],
                                     usage=types.SimpleNamespace(model_dump=lambda: {"input_tokens": 10}))
        return ClaudeClient(mock.Mock(**{"messages.create.return_value": resp}), effort="medium", thinking_tokens=100)

    def test_data_url_images_effort_and_usage(self):
        client = self.fake()
        shot = {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
        self.assertEqual(complete(client, "m", "sys", [shot, {"type": "text", "text": "t"}], 50), "{}")
        kw = client.client.messages.create.call_args.kwargs
        self.assertEqual(kw["messages"][0]["content"][0],
                         {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}})
        self.assertEqual(kw["max_tokens"], 150)
        self.assertEqual(kw["output_config"], {"effort": "medium"})
        self.assertNotIn("temperature", kw)  # Sonnet / Opus 5.5 reject sampling parameters
        self.assertEqual(client.usage, [{"input_tokens": 10}])

    def test_truncated_or_refused_reply_raises_so_the_planner_retries(self):
        for reason in ("max_tokens", "refusal"):
            with self.assertRaises(RuntimeError):
                complete(self.fake(reason), "m", "sys", "hi")


class OpenAgentIntegrationTest(unittest.TestCase):
    """Drives OpenClosureAgent.predict with faked endpoint replies (no network)."""

    def make_agent(self, **kw):
        return OpenClosureAgent(model="Qwen3.8-27B", base_url="http://127.0.0.1:9/v1", **kw)

    def run_turns(self, agent, replies, n_predicts=1, planner=None):
        sent = []

        def fake_llm(payload, model=None):
            sent.append(payload)
            return next(replies)

        planner = planner or fake_endpoint("<think>plan</think>" + PLAN_JSON, GRAPH_JSON)
        obs = {"screenshot": _png()}
        with mock.patch.object(agent, "_make_planner_client", return_value=planner), \
                mock.patch.object(agent, "call_llm", side_effect=fake_llm):
            outs = [agent.predict("Put 5 in A1", obs) for _ in range(n_predicts)]
        return outs, sent

    def test_full_loop_with_completion_gate(self):
        agent = self.make_agent()
        replies = iter([
            turn("Type 5 in A1", ledger_call(op="start_step", step_id="A1"),
                 computer_call(action="left_click", coordinate="[100, 100]"), computer_call(action="type", text="5")),
            turn("Mark A1 done", ledger_call(op="finish_step", step_id="A1")),  # ledger-only: answered in-process
            turn("Finish", computer_call(action="finished", status="success")),  # unverified: gated
            turn("Verify and finish", ledger_call(op="verify", constraint_id="C1", passed="true", evidence="A1 shows 5"),
                 computer_call(action="finished", status="success")),
        ])
        (first, second), sent = self.run_turns(agent, replies, 2)
        self.assertIn("pyautogui.click(", first[1][0])  # ledger call not sent to the VM
        self.assertEqual(second[1], ["DONE"])
        system = sent[0]["messages"][0]["content"][0]["text"]
        self.assertIn('"name": "closure_ledger"', system)
        self.assertIn("computer_use action=finished", system)  # the shared prompt's finish wording, adapted
        self.assertNotIn("reply without tool calls", system)
        self.assertIn("<constraint_closure_plan>", sent_text(sent[0]))
        self.assertIn("[closure_ledger]\\nStarted A1", sent_text(sent[1]))
        self.assertIn("C1 is now CLOSED", sent_text(sent[2]))
        self.assertIn("Constraint closure gate", sent_text(sent[3]))
        self.assertEqual(len(sent), 4)
        self.assertEqual(agent.ledger.metrics["completion_blocks"], 1)
        self.assertEqual(agent.ledger.metrics["ledger_only_turns"], 1)
        self.assertEqual(agent.ledger.status("C1"), "VERIFIED")
        self.assertEqual(len(agent.plan_info["planner_usage"]), 2)  # planner + graph call, for cost reporting

    def test_ledger_only_turns_are_capped(self):
        agent = self.make_agent()
        replies = iter([turn("Check", ledger_call(op="status")) for _ in range(10)])
        [(_, codes)], sent = self.run_turns(agent, replies)
        self.assertEqual(codes, [NOOP_COMMAND])  # gives up and spends a no-op step instead of ending the task
        self.assertEqual(agent.ledger.metrics["ledger_only_turns"], 3)
        self.assertEqual(len(sent), 4)

    def test_failed_check_tells_the_model_how_to_recover(self):
        agent = self.make_agent()
        replies = iter([
            turn("Type", ledger_call(op="start_step", step_id="A1"), computer_call(action="type", text="6")),
            turn("Done typing", ledger_call(op="finish_step", step_id="A1"),
                 ledger_call(op="verify", constraint_id="C1", passed="false", evidence="A1 shows 6"),
                 computer_call(action="left_click", coordinate="[100, 100]")),
            turn("Retype", ledger_call(op="start_step", step_id="A1"), computer_call(action="type", text="5")),
        ])
        _, sent = self.run_turns(agent, replies, 3)
        self.assertIn("C1 FAILED", sent_text(sent[2]))
        self.assertIn("computer_use action=finished, status=failure", sent_text(sent[2]))  # not [INFEASIBLE]
        self.assertEqual(agent.ledger.status("C1"), "OPEN")  # redoing A1 reopened it

    def test_planner_failure_falls_back_to_plain_agent(self):
        agent = self.make_agent()
        replies = iter([turn("Click", computer_call(action="left_click", coordinate="[10, 10]"))])
        _, sent = self.run_turns(agent, replies, planner=fake_endpoint(*["no json here"] * 3))
        self.assertIsNone(agent.ledger)
        self.assertNotIn("closure_ledger", sent[0]["messages"][0]["content"][0]["text"])

    def test_none_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            self.make_agent(verification_policy="none")

    def test_reset_starts_a_fresh_plan(self):
        agent = self.make_agent()
        self.run_turns(agent, iter([turn("Click", computer_call(action="left_click", coordinate="[10, 10]"))]))
        agent.reset()
        self.assertIsNone(agent.ledger)
        self.assertFalse(agent._plan_attempted)

    def test_ledger_call_parsing(self):
        calls = extract_ledger_calls(
            ledger_call(op="verify", constraint_id="C2", passed="False", evidence="total is $9,450")
            + computer_call(action="left_click", coordinate="[1, 2]")
            + ledger_call(op="add_step", description="fix total", affects='["C1", "C2"]', kind="edit")
            + ledger_call(op="report_change", affects="C3, C4"))
        self.assertEqual(calls, [
            {"op": "verify", "constraint_id": "C2", "passed": False, "evidence": "total is $9,450"},
            {"op": "add_step", "description": "fix total", "affects": ["C1", "C2"], "kind": "edit"},
            {"op": "report_change", "affects": ["C3", "C4"]}])


class ClosureRunnerTest(unittest.TestCase):
    """scripts/osworld_closure.py adds the closure layer to the open-model baseline's own agent."""

    def test_closure_agent_keeps_the_baseline_harness(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import osworld_closure
        args = types.SimpleNamespace(model="Qwen3.8-27B", base_url="http://127.0.0.1:9/v1", max_tokens=16384,
                                     policy="closurefirst", closure_rule="ratio_ls",
                                     no_closure_reopen=False, planner_model=None, planner_base_url=None,
                                     no_planner_thinking=False, graph_samples=1, graph_review=False,
                                     planner_provider="openai", planner_effort="medium")
        sent = []
        replies = iter([turn("Click", ledger_call(op="start_step", step_id="A1"),
                             computer_call(action="left_click", coordinate="[10, 10]"))])

        def endpoint(**kw):  # the baseline's own call_llm runs, against a fake endpoint
            sent.append(kw)
            return types.SimpleNamespace(usage=None, choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content=next(replies)), finish_reason="stop")])

        with mock.patch("openai.OpenAI") as fake_openai:  # bound when make_agent runs
            fake_openai.return_value.chat.completions.create.side_effect = endpoint
            agent = osworld_closure.make_agent(args)
            base = osworld_closure.osworld_baseline.make_agent(args)
            with mock.patch.object(agent, "_make_planner_client", return_value=fake_endpoint(PLAN_JSON, GRAPH_JSON)):
                agent.predict("Put 5 in A1", {"screenshot": _png()})
        self.assertIn(type(base).__qualname__, [c.__qualname__ for c in type(agent).__mro__])
        self.assertEqual((agent.temperature, agent.top_p, agent.images_to_keep), (0.6, 0.95, 5))
        messages = sent[0]["messages"]
        system_texts = [b["text"] for b in messages[0]["content"]]
        self.assertTrue(any("Complete output syntax example" in t for t in system_texts))  # baseline addition
        self.assertIn("closure_ledger", system_texts[0])
        self.assertEqual(sent[0]["seed"], 42)  # the baseline's sampling settings
        self.assertEqual(agent.ledger.active, "A1")
        self.assertEqual(len(agent.inference_stats), 1)

    def test_worker_patch_builds_the_closure_agent(self):
        # one_task points the baseline's task runner at the closure agent; building it must not recurse
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import osworld_closure
        args = types.SimpleNamespace(model="Qwen3.8-27B", base_url="http://127.0.0.1:9/v1", max_tokens=16384,
                                     policy="closurefirst", closure_rule="ratio_ls",
                                     no_closure_reopen=False, planner_model=None, planner_base_url=None,
                                     no_planner_thinking=False, graph_samples=1, graph_review=False,
                                     planner_provider="openai", planner_effort="medium")
        original = osworld_closure.osworld_baseline.make_agent
        try:
            with mock.patch("openai.OpenAI"):
                osworld_closure.osworld_baseline.make_agent = osworld_closure.make_agent
                agent = osworld_closure.osworld_baseline.make_agent(args)
        finally:
            osworld_closure.osworld_baseline.make_agent = original
        self.assertEqual(type(agent).__name__, "ClosureBaselineAgent")
        self.assertEqual(agent.verification_policy, "closurefirst")


class FormatRetryTest(unittest.TestCase):
    """Both arms re-ask a reply the parser cannot execute instead of ending the episode on it."""

    ARGS = dict(model="Qwen3.8-27B", base_url="http://127.0.0.1:9/v1", max_tokens=16384,
                policy="closurefirst", closure_rule="ratio_ls",
                no_closure_reopen=False, planner_model=None, planner_base_url=None,
                no_planner_thinking=False, graph_samples=1, graph_review=False,
                planner_provider="openai", planner_effort="medium")

    def run_agent(self, replies, closure=False, n_predicts=1, **overrides):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import osworld_closure
        sent = []
        replies = iter(replies)

        def endpoint(**kw):
            sent.append(kw)
            return types.SimpleNamespace(usage=None, choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content=next(replies)), finish_reason="stop")])

        args = types.SimpleNamespace(**self.ARGS | overrides)
        with mock.patch("openai.OpenAI") as fake_openai:
            fake_openai.return_value.chat.completions.create.side_effect = endpoint
            agent = (osworld_closure.make_agent if closure else osworld_closure.osworld_baseline.make_agent)(args)
            agent.reset()
            with mock.patch.object(agent, "_make_planner_client", create=True,
                                   return_value=fake_endpoint(PLAN_JSON, GRAPH_JSON)):
                outs = [agent.predict("Put 5 in A1", {"screenshot": _png()}) for _ in range(n_predicts)]
        return agent, outs, sent

    def test_prose_only_reply_is_re_asked_with_a_note(self):
        agent, [(_, codes)], sent = self.run_agent([
            "<think>looking</think>\nA2 looks right. Let me check B2.",  # parser: FAIL
            turn("Click B2", computer_call(action="left_click", coordinate="[10, 10]"))])
        self.assertIn("pyautogui.click(", codes[0])
        self.assertEqual(len(sent), 2)
        self.assertIn("[harness] Nothing from your previous response was executed", sent_text(sent[1]))
        self.assertNotIn("[harness]", sent_text(sent[0]))
        self.assertEqual(agent.inference_stats[0]["format_retry"], "it had no computer_use tool call")
        self.assertNotIn("format_retry", agent.inference_stats[1])

    def test_action_without_call_and_unknown_action_are_re_asked(self):
        _, [(_, codes)], sent = self.run_agent([
            turn("Click B2"),  # <action> but no <tool_call>: parser says DONE
            turn("Press c", computer_call(action="c")),  # unknown action: FAIL
            turn("Click B2", computer_call(action="left_click", coordinate="[10, 10]"))])
        self.assertIn("pyautogui.click(", codes[0])
        self.assertIn("unusable computer_use call (action 'c')", sent_text(sent[2]))

    def test_retries_are_capped_then_the_parser_result_stands(self):
        agent, [(_, codes)], sent = self.run_agent(["no call"] * 5)
        self.assertEqual(codes, ["FAIL"])
        self.assertEqual(len(sent), 3)  # first reply + FORMAT_RETRIES

    def test_explicit_finish_is_not_re_asked(self):
        for action, expected in (("finished", "DONE"), ("terminate", "DONE"), ("call_user", "DONE")):
            _, [(_, codes)], sent = self.run_agent([turn("Done", computer_call(action=action, status="success",
                                                                                 text="all set"))])
            self.assertEqual((codes, len(sent)), ([expected], 1), action)

    def test_closure_ledger_only_turn_is_not_re_asked_by_the_harness(self):
        agent, [(_, codes)], sent = self.run_agent([
            turn("Start", ledger_call(op="start_step", step_id="A1")),
            turn("Type", computer_call(action="type", text="5"))], closure=True)
        self.assertIn("pyautogui.press('5')", codes[0])
        self.assertNotIn("[harness]", sent_text(sent[1]))
        self.assertIn("[closure_ledger]", sent_text(sent[1]))
        self.assertEqual(agent.ledger.metrics["ledger_only_turns"], 1)

    def test_malformed_done_does_not_use_up_the_completion_gate(self):
        agent, [(_, codes)], sent = self.run_agent([
            turn("All done"),  # parser DONE, no finish call: a format slip, re-asked by the harness
            turn("Finish", computer_call(action="finished", status="success")),  # real finish: gated
            turn("Click", computer_call(action="left_click", coordinate="[10, 10]"))], closure=True)
        self.assertIn("pyautogui.click(", codes[0])
        self.assertIn("[harness]", sent_text(sent[1]))
        self.assertIn("Constraint closure gate", sent_text(sent[2]))
        self.assertEqual(agent.ledger.metrics["completion_blocks"], 1)

    def test_bare_prompt_sends_only_the_benchmark_instruction(self):
        # Policy none: no system message, no harness text; the action interface comes only via the tools field
        click = turn("Click", computer_call(action="left_click", coordinate="[10, 10]"))
        agent, _, sent = self.run_agent([click, click], n_predicts=2, prompt="bare")
        for request in sent:
            self.assertNotIn("system", [m["role"] for m in request["messages"]])
            self.assertEqual(request["tool_choice"], "none")
            [tool] = request["tools"]
            self.assertEqual(tool["function"]["name"], "computer_use")
            self.assertNotIn("Use this", json.dumps(tool))
        first = sent[0]["messages"][0]["content"]
        self.assertEqual([b["type"] for b in first], ["image_url", "text"])
        self.assertEqual(first[1]["text"], "Put 5 in A1")
        # Later turns carry only the screenshot in the chat template's own tool-response wrapper
        user_texts = [b["text"] for m in sent[1]["messages"] if m["role"] == "user" for b in m["content"]
                      if b["type"] == "text"]
        self.assertEqual(user_texts, ["Put 5 in A1", "<tool_response>\n", "\n</tool_response>"])

    def test_bare_prompt_re_asks_by_resampling_without_a_note(self):
        _, [(_, codes)], sent = self.run_agent([
            "<think>looking</think>\nA2 looks right.",  # parser: FAIL
            turn("Click B2", computer_call(action="left_click", coordinate="[10, 10]"))], prompt="bare")
        self.assertIn("pyautogui.click(", codes[0])
        self.assertEqual([r["seed"] for r in sent], [42, 43])
        self.assertNotIn("[harness]", sent_text(sent[1]))

    def test_baseline_prompt_is_executor_only_in_both_arms(self):
        # Harness prompt: planning and verification may come only from the closure layer, never from the shared prompt
        for closure in (False, True):
            _, _, sent = self.run_agent([turn("Click", computer_call(action="left_click", coordinate="[10, 10]"))],
                                        closure=closure)
            system = sent_text({"messages": sent[0]["messages"][:1]})
            for phrase in ("verify the visible", "Before starting a task", "progress assessment",
                           "assess progress", "plan text inputs"):
                self.assertNotIn(phrase, system, (closure, phrase))
            self.assertIn("finish with status=failure instead of using CLI tools", system)
            self.assertEqual("closure_ledger" in system, closure)


class ClosureBenchScoringTest(unittest.TestCase):
    def test_gold_graph_scores_perfectly(self):
        gold = SCENARIOS["budget_email"]
        s = score(gold.copy(), gold)
        self.assertEqual((s["D"]["f1"], s["prereq"]["f1"]), (1.0, 1.0))
        self.assertEqual((s["complete_writers"], s["premature_closures"], s["exact_D"]), (1.0, 0.0, True))

    def test_missed_last_writer_is_a_premature_closure(self):
        gold = SCENARIOS["budget_email"]
        pred = gold.copy()
        pred.by_id()["A7"].affects = []  # attaching the PDF is the last writer of C2
        s = score(pred, gold)
        self.assertEqual(s["missed_D"], [("A7", "C2")])
        self.assertAlmostEqual(s["premature_closures"], 1 / 3)
        self.assertAlmostEqual(s["complete_writers"], 2 / 3)
        self.assertEqual(s["D"]["precision"], 1.0)


class TestClosureTuning(unittest.TestCase):
    """2026-11-02 additions for the Pointer-harness closurefirst arm."""

    def graph(self):
        from constraint_closure.graph import Action, Constraint, TaskGraph
        return TaskGraph(constraints=[Constraint("C1", weight=1), Constraint("C2", weight=1)], actions=[
            Action("A1", kind="navigate"),  # writes nothing
            Action("A2", affects=["C1"]), Action("A3", affects=["C2"]), Action("A4", kind="read"),
            Action("A5", affects=["C1"])])

    def test_exact_rule_is_optimal_and_keeps_planner_order_on_ties(self):
        from constraint_closure.graph import build_precedence, closure_objective
        from constraint_closure.optimizer import optimal_order
        g = self.graph()
        preds = build_precedence(g).preds
        exact = closure_first(g, preds, "exact")
        self.assertEqual(closure_objective(exact, g), closure_objective(optimal_order(g, preds), g))
        # C2 closes first (A3), then C1 (A2, A5); A2 before A5 as the planner had it
        self.assertEqual([a for a in exact if a in ("A2", "A3", "A5")], ["A3", "A2", "A5"])
        # A graph where the planner order is already optimal is left alone
        from constraint_closure.graph import Action, Constraint, TaskGraph
        g2 = TaskGraph(constraints=[Constraint("C1")], actions=[Action("A1", affects=["C1"]), Action("A2", affects=["C1"])])
        self.assertEqual(closure_first(g2, build_precedence(g2).preds, "exact"), ["A1", "A2"])

    def test_unrelated_actions_stay_in_place(self):
        g = self.graph()
        moved = build_schedule(g, "closurefirst", "exact")
        kept = build_schedule(g, "closurefirst", "exact", unrelated_in_place=True)
        self.assertEqual(moved.order[-2:], ["A1", "A4"])  # default: actions writing nothing go last
        self.assertEqual(kept.order[0], "A1")
        self.assertEqual(kept.closure_point, moved.closure_point)
        self.assertEqual(kept.order.index("A4"), kept.order.index("A3") + 1)  # after its planner predecessor

    def test_json_objects_in_a_row_are_merged(self):
        from constraint_closure.planner import _extract_json
        self.assertEqual(_extract_json('{"actions": [1]}\n\n{"derived": []}'), {"actions": [1], "derived": []})
        self.assertEqual(_extract_json('```json\n{"a": {"b": 1}}\n```'), {"a": {"b": 1}})
        with self.assertRaises(ValueError):
            _extract_json('{"a": 1} {"b": }')

    def test_derived_constraints_inherit_writers(self):
        from constraint_closure.graph import Action, Constraint, TaskGraph
        from constraint_closure.planner import apply_derived
        g = TaskGraph(constraints=[Constraint("C1"), Constraint("C2"), Constraint("C3")], actions=[
            Action("A1", affects=["C1"]), Action("A2", affects=["C2"]), Action("A3", kind="commit", affects=["C1"])])
        out, added = apply_derived('{"derived": [{"id": "C2", "from": ["C1"]}, {"id": "C3", "from": ["C2"]}]}', g)
        self.assertEqual(sorted(added), [("A1", "C2"), ("A1", "C3"), ("A2", "C3")])
        self.assertEqual(out.by_id()["A3"].affects, ["C1"])  # commits are left alone

if __name__ == "__main__":
    unittest.main()
