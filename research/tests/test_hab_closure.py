"""HAB closurefirst planning module: graph adjustments and milestone rendering (no LLM, no browser)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "HealthAdminBench"))
closure = pytest.importorskip("hab_pointer.closure")

from constraint_closure.graph import Action, Constraint, TaskGraph  # noqa: E402
from pointer_harness.closure_planner import schedule_plan  # noqa: E402


def graph():
    return TaskGraph(task="t", constraints=[
        Constraint("C1", "remittance tab opened", 1, "", []),
        Constraint("C2", "note names the patient and codes", 3, "read the note", ["A4"]),
        Constraint("C3", "disposition submitted once", 3, "", []),
    ], actions=[
        Action("A1", "open denial", "read", [], ["C1"]),
        Action("A2", "remittance read", "read", ["A1"], ["C1", "C2"]),
        Action("A3", "type the note", "edit", ["A2"], ["C2"]),
        Action("A4", "submit", "commit", ["A3"], ["C2", "C3"]),
    ])


def test_adjust_graph_ungates_commit_and_drops_review():
    g, info = closure.adjust_graph(graph())
    assert info["commit_edges_removed"] == [("A4", "C2")]
    assert info["review_constraints_dropped"] == ["C1"]
    assert [c.id for c in g.constraints] == ["C2", "C3"]
    assert g.by_id()["A4"].affects == ["C3"]
    assert graph().by_id()["A4"].affects == ["C2", "C3"]  # input untouched


def test_commit_only_writer_keeps_its_edge():
    g0 = graph()
    g0.by_id()["A3"].affects = []
    g0.by_id()["A2"].affects = ["C1"]
    g, info = closure.adjust_graph(g0)
    assert "commit_edges_removed" not in info and "C2" in g.by_id()["A4"].affects


def test_note_checkpoint_before_submit_and_case_file_on_reads():
    g, _ = closure.adjust_graph(graph())
    plan, info = schedule_plan("t", g, checkpoint=closure.HAB_CHECKPOINT_TEXT, read_suffix=closure.CASE_FILE_SUFFIX)
    texts = [m.description for m in plan.milestones]
    submit = next(i for i, t in enumerate(texts) if t.startswith("submit"))
    check = next(i for i, t in enumerate(texts) if "note names the patient" in t)
    assert check < submit
    assert all("Case file:" in t for t in texts if t.startswith(("open denial", "remittance read")))
    assert "Case file:" not in texts[submit]


def test_planner_prompt_uses_benchmark_date():
    from harness.benchmark_clock import BENCHMARK_DATE_LONG
    p = closure.hab_planner_prompt()
    assert BENCHMARK_DATE_LONG in p and "{" not in p.split("Output ONLY")[0]


def test_hab_case_file_suffix_renders_in_the_current_view():
    """11-26: the HAB closurefirst executor sees only the current milestone; what it records under the
    case-file suffix's label is what the current view carries forward."""
    from pointer.types import Milestone, Plan
    from pointer_harness import plan_view as pv
    first = "Referral read. " + closure.CASE_FILE_SUFFIX
    plan = Plan("t", [Milestone(first), Milestone("Form filled."), Milestone("Submitted.")])
    assert pv.case_file(first) == ""  # the suffix's own quote of the label is no case file
    plan.update_milestone(1, first + " Case file: CPT 27447 x1")
    plan.mark_current_completed()
    text = pv.render(plan, "current")
    assert "- from milestone 1: CPT 27447 x1" in text and "Submitted." not in text


def test_hab_agent_plan_view_defaults_by_arm():
    agent_mod = pytest.importorskip("hab_pointer.agent")
    from pointer_harness import plan_view as pv
    pointer = agent_mod.PointerHABAgent(planning="pointer")
    cf = agent_mod.PointerHABAgent(planning="closurefirst")
    assert (pointer.plan_view, cf.plan_view) == ("full", "current")
    assert (pointer.executor.plan_view, cf.executor.plan_view) == ("full", "current")
    assert cf.executor.system == pointer.executor.system + pv.VIEW_NOTE
    assert agent_mod.PointerHABAgent(planning="closurefirst", plan_view="full").executor.system == \
        pointer.executor.system


def test_hab_run_script_passes_the_plan_view():
    import argparse
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "hab_pointer_runner", Path(__file__).resolve().parents[1] / "scripts/hab_pointer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    args = argparse.Namespace(model="Qwen3.8-27B", planning="closurefirst", plan_view="current", base_url="u",
                              gate_effort="high", planner_effort="high", task_timeout_min=180, benchmark_date=True,
                              max_retries=1, url="http://localhost:3002", max_steps=None, closure_graph="typed",
                              result_checks="inline")
    cmd = mod.command(args, "t.json", Path("/tmp/run"))
    assert 'plan_view="current"' in cmd and 'closure_graph="typed"' in cmd and 'result_checks="inline"' in cmd


def typed_graph():
    """Plan as the generator tends to write it: reads 'affect' the note, the decision is gated on the last commit
    only, Submit 'affects' the note it finalizes."""
    return TaskGraph(task="t", constraints=[
        Constraint("C1", "remittance tab opened", 1, "", ["A6"]),
        Constraint("C2", "appeal is within the deadline", 3, "", ["A6"]),
        Constraint("C3", "appeal form fields match the denial", 3, "", ["A4"]),
        Constraint("C4", "appeal submitted once", 3, "", []),
        Constraint("C5", "note names the patient and codes", 3, "", ["A6"]),
        Constraint("C6", "disposition submitted once", 3, "", []),
    ], actions=[
        Action("A1", "open remittance tab", "read", [], ["C1", "C2", "C5"]),
        Action("A2", "decide", "read", ["A1"], ["C2"]),
        Action("A3", "fill the appeal form", "edit", ["A2"], ["C3"]),
        Action("A4", "submit the appeal", "commit", ["A3"], ["C4"]),
        Action("A5", "type the note", "edit", ["A4"], ["C5"]),
        Action("A6", "submit disposition", "commit", ["A5"], ["C5", "C6"]),
    ])


TYPES = {"C1": "review", "C2": "decision", "C3": "data", "C4": "result", "C5": "data", "C6": "result"}


def test_adjust_typed_rules():
    g, info = closure.adjust_typed(typed_graph(), TYPES)
    assert [c.id for c in g.constraints] == ["C2", "C3", "C4", "C5", "C6"]  # review dropped
    by = g.by_id()
    assert by["A1"].affects == [] and by["A2"].affects == []  # reads keep no data edges; decision has no writer
    assert by["A6"].affects == ["C6"]  # Submit does not change the note it finalizes
    assert next(c for c in g.constraints if c.id == "C2").required_for == ["A4"]  # decision gated on first commit
    assert ("A6", "C5") in info["edges_removed"] and info["review_constraints_dropped"] == ["C1"]


def test_typed_schedule_checks_decision_before_first_commit_and_note_before_submit():
    g, _ = closure.adjust_typed(typed_graph(), TYPES)
    plan, info = schedule_plan("t", g, checkpoint=closure.HAB_CHECKPOINT_TEXT)
    steps = info["steps"]
    assert steps.index("V:C2") < steps.index("A4")
    assert steps.index("V:C3") < steps.index("A4")
    assert steps.index("A5") < steps.index("V:C5") < steps.index("A6")
    assert "V:C1" not in steps


def test_constraint_types_parses_samples_and_ignores_junk():
    raw = ('{"actions": [], "constraints": [{"id": "C1", "type": "Review"}, {"id": "C2", "type": "bogus"}]}'
           '\n\n---\n\n{"actions": [], "constraints": [{"id": "C1", "type": "data"}, {"id": "C2", "type": "result"}]}')
    assert closure.constraint_types(raw) == {"C1": "review", "C2": "result"}
    assert closure.constraint_types("not json") == {}


def test_untyped_constraints_are_left_alone():
    g, _ = closure.adjust_typed(typed_graph(), {})
    assert [a.affects for a in g.actions] == [a.affects for a in typed_graph().actions]


def test_graph_mode_selects_prompt():
    from constraint_closure.planner import GRAPH_SYSTEM_PROMPT  # noqa: F401
    typed = closure.HABClosurePlanner(None, graph_mode="typed", client=object())
    base = closure.HABClosurePlanner(None, graph_mode="base", client=object())
    assert typed.graph_system() == closure.HAB_GRAPH_PROMPT and base.graph_system() is None
    with pytest.raises(ValueError):
        closure.HABClosurePlanner(None, graph_mode="nope", client=object())


def test_inline_result_checks_fold_into_commit_milestone():
    g, _ = closure.adjust_typed(typed_graph(), TYPES)
    results = frozenset(c for c, t in TYPES.items() if t == "result")
    full, _ = schedule_plan("t", g, checkpoint=closure.HAB_CHECKPOINT_TEXT)
    inline, _ = schedule_plan("t", g, checkpoint=closure.HAB_CHECKPOINT_TEXT, inline_results=results)
    n_ck = lambda p: sum(m.description.startswith("Checkpoint:") for m in p.milestones)  # noqa: E731
    assert n_ck(inline) == n_ck(full) - 2  # C4 after the appeal submit, C6 after the disposition submit
    texts = [m.description for m in inline.milestones]
    assert any(t.startswith("submit the appeal") and "confirm on the page that appeal submitted once" in t
               for t in texts)
    assert any("note names the patient" in t and t.startswith("Checkpoint:") for t in texts)  # pre-commit kept


def test_result_checks_option():
    p = closure.HABClosurePlanner(None, graph_mode="typed", result_checks="inline", client=object())
    assert p.inline_results({"types": TYPES}) == {"C4", "C6"}
    assert closure.HABClosurePlanner(None, graph_mode="typed", client=object()).inline_results({"types": TYPES}) \
        == frozenset()
