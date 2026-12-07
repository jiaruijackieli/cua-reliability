"""Tests for the casefile arm's guards (no browser, no model calls).

    cd HealthAdminBench && PYTHONPATH=.:../research:../research/vendor .venv/bin/python -m pytest ../research/tests/test_hab_casefile.py
"""
import types

import pytest

pytest.importorskip("harness")

from hab_casefile import agent as A  # noqa: E402


@pytest.mark.parametrize("label,commit", [
    ("button 'Submit Disposition'", True), ("button '✓ Clear from Worklist'", True), ("button 'Save'", True),
    ("button 'Send Fax'", True), ("button 'Sign In'", False), ("button 'View →'", False),
    ("button 'Download'", False), ("button '▸ Diagnoses'", False), ("button 'Add'", False),
    ("button 'Search'", False), ("button 'Start Appeal'", False),
])
def test_commit_controls(label, commit):
    assert bool(A.COMMIT_RE.search(label)) is commit


def episode_stub(labels: dict):
    ep = types.SimpleNamespace(steps=3, approved=None, overrides=[], commits=[])
    ep.browser = types.SimpleNamespace(label=lambda ref: labels.get(ref, ""))
    for name in ("exec_guard_factory", "harvest_guard", "final_guard"):
        setattr(ep, name, types.MethodType(getattr(A.Episode, name), ep))
    return ep


LABELS = {"submit": "button 'Submit Request'", "tab": "button '▸ Services'", "note": "button '✉ Note'",
          "view": "button 'View →'", "portal": "link 'Open Payer A Portal →'", "nav": "link 'Submit Authorizations'",
          "appeal": "button 'Start Appeal'", "signin": "button 'Sign In'"}


def test_commit_needs_approval_and_any_edit_cancels_it():
    ep = episode_stub(LABELS)
    guard = ep.exec_guard_factory("")
    assert guard({"kind": "click", "ref": "submit"})  # blocked without an audit
    ep.approved = "D1"
    assert guard({"kind": "fill", "ref": "x", "text": "a"}) is None  # an edit after approval ...
    assert ep.approved is None
    assert guard({"kind": "click", "ref": "submit"})  # ... cancels it
    ep.approved = "D1"
    assert guard({"kind": "click", "ref": "submit"}) is None  # approved, unchanged: allowed once
    assert ep.approved is None
    assert guard({"kind": "click", "ref": "tab"}) is None


def test_navigation_override_is_logged():
    ep = episode_stub(LABELS)
    assert ep.exec_guard_factory("sidebar link, opens the request form")({"kind": "click", "ref": "nav"}) is None
    assert ep.overrides and ep.overrides[0]["label"] == LABELS["nav"]


def test_harvest_and_final_audit_are_read_only():
    ep = episode_stub(LABELS)
    for guard in (ep.harvest_guard, ep.final_guard):
        assert guard({"kind": "click", "ref": "submit"})
        assert guard({"kind": "click", "ref": "note"})
        assert guard({"kind": "click", "ref": "appeal"})
        assert guard({"kind": "click", "ref": "portal"}) is None  # read-only payer lookups are allowed (v2)
        assert guard({"kind": "click", "ref": "signin"}) is None
        assert guard({"kind": "click", "ref": "tab"}) is None
        assert guard({"kind": "click", "ref": "view"}) is None
    assert ep.harvest_guard({"kind": "fill", "ref": "filter", "text": "Aetna"}) is None  # list filters are reads
    assert ep.final_guard({"kind": "fill", "ref": "filter", "text": "Aetna"})


def test_dropdown_options_and_tabs_are_not_commit_controls():
    assert not A.is_commit("disposition-option-corrected-claim-resubmit", "button 'Corrected Claim - Resubmit'")
    assert not A.is_commit("x", "option 'Submit later'")
    assert not A.is_commit("tab-submit-history", "button 'Submissions'")
    assert A.is_commit("submit-disposition-button", "button 'Submit Disposition'")
    ep = episode_stub({"opt": "button 'Corrected Claim - Resubmit'"})
    assert ep.exec_guard_factory("")({"kind": "click", "ref": "disposition-option-corrected-claim-resubmit"}) is None


def test_url_navigation_is_blocked_everywhere():
    ep = episode_stub(LABELS)
    for guard in (ep.harvest_guard, ep.exec_guard_factory(""), ep.final_guard):
        assert guard({"kind": "goto", "url": "/emr/denied/DEN-004"})


def test_a_committed_deliverable_cannot_be_committed_again():
    ep = episode_stub(LABELS)
    ep.audits, ep.commits = [], []
    ep.work_order = {"deliverables": [{"id": "D1"}], "key_facts": []}
    ep.deliverable = types.MethodType(A.Episode.deliverable, ep)
    ep.pre_commit_audit = types.MethodType(A.Episode.pre_commit_audit, ep)
    guard = ep.exec_guard_factory("")
    ep.approved = "D1"
    assert guard({"kind": "click", "ref": "submit"}) is None
    assert ep.commits and ep.commits[0]["deliverable"] == "D1"
    r = ep.pre_commit_audit("D1", {})  # no model call: refused before auditing
    assert r["approve"] is False and r.get("duplicate")


# open-model operator

from hab_casefile import llm as L  # noqa: E402
from hab_casefile import prompts as P  # noqa: E402

STEP = {"observation": "form", "ledger": [{"id": "D1", "status": "in_progress", "notes": ""}],
        "actions": [{"kind": "fill", "ref": "member-id", "text": "ABC123456"}], "request_audit": "", "finished": False}


def test_parse_takes_the_fenced_answer_after_thinking():
    import json
    decoy = json.dumps({**STEP, "actions": []})
    text = f"<think>maybe ```json\n{decoy}\n```</think>Plan: fill it.\n```json\n{json.dumps(STEP)}\n```"
    assert L.parse_json_answer(text, P.EXECUTE_SCHEMA) == STEP
    assert L.parse_json_answer("ok " + json.dumps(STEP), P.EXECUTE_SCHEMA) == STEP  # unfenced fallback


@pytest.mark.parametrize("text,msg", [
    ("no json here", "no JSON"), ('```json\n{"observation": "x",}\n```', "not valid JSON"),
    ('{"observation": "x"}', "lacks required keys"),
    ('{"observation": "x", "ledger": [], "actions": "click", "request_audit": "", "finished": false}', "'actions'"),
])
def test_parse_errors_tell_the_model_what_to_fix(text, msg):
    with pytest.raises(ValueError, match=msg):
        L.parse_json_answer(text, P.EXECUTE_SCHEMA)


def test_blocks_convert_to_openai_content():
    import base64
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720)).save(buf, format="PNG")
    out = L.to_openai([L.text_block("hi", cache=True), L.png_block(buf.getvalue())])
    assert out[0] == {"type": "text", "text": "hi"}
    assert out[1]["type"] == "image_url" and out[1]["image_url"]["url"].startswith("data:image/png;base64,")
    base64.b64decode(out[1]["image_url"]["url"].split(",", 1)[1])


def test_open_model_reasks_once_then_answers():
    import json
    replies = iter(["<think>x</think>no json", f"```json\n{json.dumps(STEP)}\n```"])
    seen = []

    def create(**kw):
        seen.append(kw["messages"])
        msg = types.SimpleNamespace(content=next(replies))
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, finish_reason="stop")], usage=None)

    m = L.OpenModel("Qwen3.8-27B", "http://x/v1")
    m.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
    assert m.respond("execute", "SYS", [L.text_block("page")], "operator_step", "d", P.EXECUTE_SCHEMA) == STEP
    assert len(seen) == 2 and seen[1][-1]["role"] == "user" and "could not be used" in seen[1][-1]["content"][0]["text"]
    assert m.totals()["parse_errors"] == 1 and m.totals()["usd"] == 0


def test_operator_routing():
    assert A.CasefileHABAgent().executor_model is None  # default: all-Opus arm unchanged
    a = A.CasefileHABAgent(executor_model="Qwen3.8-27B", executor_base_url="http://h:8000/v1")
    assert (a.executor_model, a.executor_base_url) == ("Qwen3.8-27B", "http://h:8000/v1")
    ep = types.SimpleNamespace(llm="claude", open_llm="qwen")
    model_for = types.MethodType(A.Episode.model_for, ep)
    assert [model_for(r) for r in ("decide", "reconcile", "review")] == ["claude"] * 3  # only the planner is Opus
    assert [model_for(r) for r in ("harvest", "execute", "audit", "final_audit")] == ["qwen"] * 4
    ep.open_llm = None
    assert model_for("execute") == "claude"


@pytest.mark.parametrize("schema", ["HARVEST_SCHEMA", "AUDIT_SCHEMA", "FINAL_AUDIT_SCHEMA", "EXECUTE_SCHEMA"])
def test_open_role_schemas_are_parseable_objects(schema):
    sc = getattr(P, schema)
    assert sc["type"] == "object" and sc["required"]


# planner cost controls (11-17)

def _undiff(rendered: str, screens: list[dict]) -> list[str]:
    """Rebuild every screen's text from the diff rendering (proves the compact evidence is lossless)."""
    import re as _re
    parts = _re.split(r"(?m)^=== SCREEN (\d+): (.*?)===\n", rendered)[1:]
    out: dict[int, list[str]] = {}
    for num, header, body in zip(parts[::3], parts[1::3], parts[2::3]):
        i, body = int(num), body[:-2] if body.endswith("\n\n") else body
        m = _re.search(r"as SCREEN (\d+) except", header)
        if not m:
            out[i] = body.split("\n")
            continue
        old, new, pos = out[int(m.group(1))], [], 0
        for ln in ([] if body == "  (no visible change)" else body.split("\n")):
            h = _re.match(r"@@ line (\d+) of SCREEN \d+ @@$", ln)
            if h:
                start = int(h.group(1)) - 1
                new += old[pos:start]
                pos = start
            elif ln[:2] == "  ":
                new.append(old[pos]); pos += 1
            elif ln[:2] == "- ":
                pos += 1
            else:
                new.append(ln[2:])
        out[i] = new + old[pos:]
    return ["\n".join(out[i]) for i in sorted(out)]


def test_evidence_diff_is_lossless_and_smaller():
    page = [f"StaticText 'row {n}'" for n in range(60)]
    s1 = {"url": "u/a", "text": "\n".join(page)}
    s2 = {"url": "u/b", "text": "button 'X'\nStaticText 'other'"}
    s3 = {"url": "u/a", "text": "\n".join(page[:10] + ["combobox 'Disposition' value='Appeal'"] + page[11:])}
    s4 = {"url": "u/a", "text": "\n".join(page[:10] + ["combobox 'Disposition' value='Appeal'"] + page[11:]) + "\nX"}
    screens = [s1, s2, s3, s4]
    full = A.render_evidence(screens, diff=False)
    compact = A.render_evidence(screens, diff=True)
    assert len(compact) < 0.6 * len(full)
    assert "as SCREEN 1 except" in compact and "as SCREEN 3 except" in compact
    assert _undiff(compact, screens) == [s["text"] for s in screens]
    assert full == "\n\n".join(f"=== SCREEN {i}: {s['url']} ===\n{s['text']}" for i, s in enumerate(screens, 1))


class _FakeClaude:
    """Records planner calls; draft 1 'streams' after a short delay so the shared layout's barrier is exercised."""
    log: list = []

    def __init__(self, model=None, client=None):
        self.model, self.calls = model, []

    def respond(self, role, system, blocks, tool_name, tool_description, schema, effort="high", max_tokens=32000,
                retries=2, tools=None, on_stream_start=None):
        import time as _t
        _FakeClaude.log.append({"role": role, "system": system, "prefix": blocks[0]["text"], "tail": blocks[-1]["text"],
                                "tools": tools, "t": _t.monotonic(), "model": self.model})
        if on_stream_start:
            _t.sleep(0.2)
            _FakeClaude.log[-1]["streamed"] = _t.monotonic()
            on_stream_start()
        self.calls.append({"role": role, "usage": {}})
        wo = {"deliverables": [{"id": "D1"}]}
        return {"issues": [], "work_order": wo} if tool_name == "review" else wo


def _decide(monkeypatch, **settings):
    monkeypatch.setattr(A, "Claude", _FakeClaude)
    _FakeClaude.log = []
    agent = A.CasefileHABAgent(**settings)
    ep = A.Episode.__new__(A.Episode)
    ep.a, ep.instruction, ep.cap, ep.steps = agent, "Do the task.", 60, 12
    ep.evidence = {"a": {"url": "u", "text": "StaticText 'x'"}}
    ep.browser = types.SimpleNamespace(log=[])
    ep.llm, ep.phase_seconds = _FakeClaude(agent.model), {}
    ep.open_llm, ep.open_planner = None, False
    ep.drafts, ep.review_issues, ep.work_order_before_review = [], [], None
    ep.decide()
    return _FakeClaude.log


def test_shared_planner_prefix_is_identical_and_drafts_wait_for_the_cache(monkeypatch):
    log = _decide(monkeypatch)
    assert [c["role"] for c in sorted(log, key=lambda c: c["t"])][-2:] == ["reconcile", "review"]
    assert len({c["system"] for c in log}) == 1 and log[0]["system"] == A.P.PLANNER_SYSTEM
    assert len({c["prefix"] for c in log}) == 1
    assert all([t["name"] for t in c["tools"]] == ["work_order", "review"] for c in log)
    first = next(c for c in log if "streamed" in c)
    later_drafts = [c for c in log if c["role"] == "decide" and c is not first]
    assert len(later_drafts) == 2 and all(c["t"] >= first["streamed"] for c in later_drafts)
    assert all("YOUR ROLE: " + c["role"].upper() in c["tail"] for c in log)


def test_legacy_planner_layout_keeps_the_old_prompts(monkeypatch):
    log = _decide(monkeypatch, planner_layout="legacy", evidence_diff=False)
    systems = {c["role"]: c["system"] for c in log}
    assert systems == {"decide": A.P.DECIDE_SYSTEM, "reconcile": A.P.RECONCILE_SYSTEM, "review": A.P.REVIEW_SYSTEM}
    assert all(c["tools"] is None for c in log)
    assert "verbatim page text" in log[0]["prefix"]
    assert {c["tail"] for c in log if c["role"] == "decide"} == {
        f"Write the work order (independent draft {i})." for i in (1, 2, 3)}


def test_draft_model_alias(monkeypatch):
    log = _decide(monkeypatch, draft_model="sonnet")
    assert {c["model"] for c in log if c["role"] == "decide"} == {A.SONNET}
    assert {c["model"] for c in log if c["role"] != "decide"} == {A.OPUS}


# all-open arm (planner=open, 11-17)

def _fake_openai(replies: list, seen: list):
    def create(**kw):
        seen.append(kw)
        text = replies.pop(0) if replies else replies_default(kw)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=types.SimpleNamespace(content=text), finish_reason="stop")], usage=None)
    return types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))


def replies_default(kw):
    wo = {"case_summary": "s", "key_facts": [], "decisions": [], "halt": {"halt": False, "reason": ""},
          "open_questions": [], "deliverables": [{"id": "D1", "title": "t", "where": "w", "fields": [],
                                                  "documents": [], "commit": "Submit", "done_when": "d"}]}
    last = kw["messages"][-1]["content"]
    last = last[-1]["text"] if isinstance(last, list) else last
    body = {"issues": [], "work_order": wo} if last.startswith("OUTPUT (review:") else wo
    return "<think>x</think>\n```json\n" + json.dumps(body) + "\n```"


import json  # noqa: E402


def test_open_planner_needs_an_executor_and_uses_no_claude(monkeypatch):
    with pytest.raises(ValueError):
        A.CasefileHABAgent(planner="open")
    seen: list = []
    monkeypatch.setattr(A, "Claude", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Claude called")))
    orig = A.OpenModel.respond

    def respond(self, *a, **k):
        self.client = _fake_openai([], seen)
        return orig(self, *a, **k)
    monkeypatch.setattr(A.OpenModel, "respond", respond)
    agent = A.CasefileHABAgent(planner="open", executor_model="Qwen3.8-27B")
    ep = A.Episode.__new__(A.Episode)
    ep.a, ep.instruction, ep.cap, ep.steps = agent, "Do the task.", 60, 12
    ep.evidence = {"a": {"url": "u", "text": "StaticText 'x'"}}
    ep.browser = types.SimpleNamespace(log=[])
    ep.llm = None  # would fail loudly if the planner touched Claude
    ep.open_llm = A.OpenModel("Qwen3.8-27B", "http://h/v1")
    ep.open_planner = True
    ep.phase_seconds, ep.drafts, ep.review_issues, ep.work_order_before_review = {}, [], [], None
    ep.decide()
    assert [c["role"] for c in ep.open_llm.calls].count("decide") == 3
    assert {c["role"] for c in ep.open_llm.calls} == {"decide", "reconcile", "review"}
    # shared prefix: same system and same first user block for every planner call; OUTPUT goes last
    assert len({kw["messages"][0]["content"] for kw in seen}) == 1
    assert len({kw["messages"][1]["content"][0]["text"] for kw in seen}) == 1
    assert all(kw["messages"][1]["content"][-1]["text"].startswith("OUTPUT (") for kw in seen)
    assert all(kw["max_tokens"] == 32768 for kw in seen)
    assert ep.work_order["deliverables"][0]["id"] == "D1"


def test_open_output_budget_fits_the_context():
    m = A.OpenModel("q", "http://h/v1", max_tokens=32768, context=131072)
    small = [{"role": "user", "content": [{"type": "text", "text": "x" * 3000}]}]
    big = [{"role": "user", "content": [{"type": "text", "text": "x" * 300000}]}]
    assert m.output_budget(small, 64000) == 32768
    assert m.output_budget(big, 64000) == 131072 - 100000 - 1024
    assert m.output_budget([{"role": "user", "content": "x" * 600000}], None) == 4096


def test_planner_work_orders_get_the_nested_shape_check():
    from hab_casefile import llm as L
    bad = '```json\n{"case_summary": "s", "key_facts": [], "decisions": [], "halt": {"halt": false, "reason": ""}, ' \
          '"open_questions": [], "deliverables": ["submit the form"]}\n```'
    L.parse_json_answer(bad, P.WORK_ORDER_SCHEMA)  # operator roles: unchanged, top level only
    with pytest.raises(ValueError, match=r"deliverables\[0\]"):
        L.parse_json_answer(bad, P.WORK_ORDER_SCHEMA, deep=True)


# 11-21 fixes: trailing text after JSON, hung tasks

@pytest.mark.parametrize("tail", [
    "}", "\n" + json.dumps({"note": "extra"}), "\nThat is my step.", "}\n```\nDone.",
])
def test_parse_ignores_text_after_the_answer_object(tail):
    # the 27B's "Extra data" failures (10 in dev20-20261118): a valid object followed by more text
    fenced = f"Plan.\n```json\n{json.dumps(STEP)}{tail}\n```"
    assert L.parse_json_answer(fenced, P.EXECUTE_SCHEMA) == STEP
    assert L.parse_json_answer(f"Plan. {json.dumps(STEP)}{tail}", P.EXECUTE_SCHEMA) == STEP


def test_parse_takes_the_last_complete_answer_and_braces_in_strings_are_fine():
    first = {**STEP, "observation": "first {draft}"}
    second = {**STEP, "observation": "a } inside { a string"}
    text = f"```json\n{json.dumps(first)}\n{json.dumps(second)}\n```"
    assert L.parse_json_answer(text, P.EXECUTE_SCHEMA) == second


def test_reask_after_a_cut_off_reply_says_so():
    import types as T
    replies = iter([("<think>long", "length"), ("```json\n" + json.dumps(STEP) + "\n```", "stop")])
    seen = []

    def create(**kw):
        seen.append(kw["messages"])
        text, finish = next(replies)
        msg = T.SimpleNamespace(content=text)
        return T.SimpleNamespace(choices=[T.SimpleNamespace(message=msg, finish_reason=finish)], usage=None)

    m = L.OpenModel("m", "http://x")
    m.client = T.SimpleNamespace(chat=T.SimpleNamespace(completions=T.SimpleNamespace(create=create)))
    assert m.respond("execute", "sys", [{"type": "text", "text": "go"}], "operator_step", "d",
                     P.EXECUTE_SCHEMA) == STEP
    assert "cut off at the output limit" in seen[1][-1]["content"][0]["text"]
    assert m.calls[0]["bad_answer_tail"] == "<think>long"


def _orchestrator():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("hab_casefile_runner",
                                                  Path(__file__).resolve().parents[1] / "scripts/hab_casefile.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_watchdog_flags_a_task_whose_playwright_driver_is_gone():
    import subprocess
    import time
    R = _orchestrator()
    args = types.SimpleNamespace(driver_grace_min=10, max_retries=1, task_timeout_min=180)
    proc = subprocess.Popen(["sh", "-c", "sleep 30 & wait"])  # a task process with a child that is no driver
    try:
        time.sleep(0.3)
        assert any("sleep" in c for _, c in R.descendants(proc.pid))
        t0 = time.time()
        assert R.hung(args, proc, t0, {}, t0 + 60) == ""  # start-up grace
        assert "no Playwright driver" in R.hung(args, proc, t0, {}, t0 + 11 * 60)
        assert R.hung(args, proc, t0, {"driver_seen": t0 + 9 * 60}, t0 + 11 * 60) == ""  # seen recently
        assert "older than 390 min" in R.hung(args, proc, t0, {"driver_seen": t0 + 400 * 60}, t0 + 400 * 60)
    finally:
        R.kill_tree(proc)
    assert proc.poll() is not None


def test_a_task_that_hung_twice_is_counted_as_zero(tmp_path):
    import importlib.util
    from pathlib import Path
    R = _orchestrator()
    (tmp_path / "casefile").mkdir()
    (tmp_path / "casefile" / "config.json").write_text(json.dumps({"tasks": ["x/fax-medium-5.json"]}))
    R.write_unscored("x/fax-medium-5.json", tmp_path, "no Playwright driver for 10 min", 25.0)
    spec = importlib.util.spec_from_file_location(
        "casefile_hab_report", Path(__file__).resolve().parents[1] / "scripts/casefile_hab_report.py")
    rep = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rep)
    s = rep.summary(rep.load(tmp_path))
    assert (s["tasks"], s["solved"], s["success"]) == (1, 0, 0.0)


# -- interaction record + viewer (11-21) ------------------------------------------------------------------------

def _viewer():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("casefile_viewer", Path(__file__).parents[1] / "scripts" / "casefile_viewer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_viewer_splits_the_action_log_over_the_turns_that_acted():
    V = _viewer()
    e = lambda phase, url, result="ok": {"phase": phase, "url": url, "result": result, "action": {"kind": "click"}}
    turns = [{"phase": "harvest", "step": 1, "url": "/a", "reply": {}, "results": ["1. click -> ok"]},
             {"phase": "execute", "step": 1, "url": "/a", "reply": {}, "audit": {"approve": True}},  # audit only
             {"phase": "execute", "step": 1, "url": "/a", "reply": {},
              "results": ["1. click -> ok", "(page changed to /b; the remaining 1 action(s) were not run)"]},
             # older runs kept no verify results: the batch stops at a failure or a page change
             {"phase": "verify", "step": 2, "url": "/b", "reply": {"actions": [{}, {}, {}]}},
             {"phase": "verify", "step": 3, "url": "/c", "reply": {"actions": [{}]}},
             {"phase": "verify", "step": 4, "url": "/c", "reply": {"done": True, "actions": []}}]
    log = [e("harvest", "/a"), e("execute", "/a"), e("verify", "/b"), e("verify", "/b", "error: x"), e("verify", "/c")]
    groups = V.match_actions(turns, log)
    assert [len(g) for g in groups] == [1, 0, 1, 2, 1, 0]


def test_viewer_finds_the_screen_each_older_turn_was_given(tmp_path):
    V = _viewer()
    for name in ("step_000_harvest.png", "step_001_execute.png"):
        (tmp_path / name).write_bytes(b"x")
    assert V.turn_screenshot(tmp_path, {"phase": "harvest", "step": 1, "results": ["1. ok"]}) == "step_000_harvest.png"
    assert V.turn_screenshot(tmp_path, {"phase": "execute", "step": 1}) == "step_001_execute.png"
    assert V.turn_screenshot(tmp_path, {"phase": "verify", "step": 9}) is None
    assert V.turn_screenshot(tmp_path, {"phase": "verify", "step": 9, "screenshot": "x.png"}) == "x.png"


def test_observe_names_every_screen_uniquely(tmp_path):
    ep = types.SimpleNamespace(out=tmp_path, steps=4, shot_names={}, turns=[], evidence={})
    ep.browser = types.SimpleNamespace(observe=lambda: {"url": "/u", "axtree": "t", "screenshot": b"png"})
    names = [A.Episode.observe(ep, "execute")["shot"] for _ in range(3)]
    assert names == ["step_004_execute.png", "step_004_execute_2.png", "step_004_execute_3.png"]
    assert all((tmp_path / n).exists() for n in names)


def test_v3_rules_ablation_drops_only_the_two_rules():
    import json, os, subprocess, sys
    from pathlib import Path
    code = ("from hab_casefile import prompts as P; import json; "
            "print(json.dumps([P.PLAYBOOK, P.PLANNER_SYSTEM, P.DECIDE_SYSTEM]))")
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    on, off = (json.loads(subprocess.run([sys.executable, "-c", code], env=dict(env, CASEFILE_V3_RULES=v),
                                         capture_output=True, text=True, check=True).stdout) for v in ("1", "0"))
    assert on[0] == P.PLAYBOOK
    for a, b in zip(on, off):
        assert "10021-69990" in a and "Authorization Determination" in a
        assert "10021-69990" not in b and "Authorization Determination" not in b
        assert a.replace(P.V3_RULES[0], "") == b
