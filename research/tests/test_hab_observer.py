"""HAB observer arm: text-only thinker + GUI observer (fake endpoints and page; no GPU, no browser)."""
import base64
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "HealthAdminBench"))
oa = pytest.importorskip("hab_pointer.observer_agent")

from hab_pointer.observer import GUIObserver, check_describe, parse_location  # noqa: E402
from pointer.types import AgentState, ExecutorAction, Plan, Milestone  # noqa: E402

REPORT = """PAGE: EHR - patient chart
ALERTS: none
CONTENT:
Member ID: XK-48213
CONTROLS:
[button] "Submit"
SCROLL: whole page visible"""
REPORT_CHANGE = REPORT.replace("ALERTS:", "CHANGE: a dialog opened\nALERTS:")
UIMATE_CLICK = ('<think>the button is at the bottom</think><action>Click the Submit button.</action>\n<tool_call>\n'
                '<function=computer_use>\n<parameter=action>\nleft_click\n</parameter>\n<parameter=coordinate>\n'
                '[412, 870]\n</parameter>\n</function>\n</tool_call>')
UIMATE_MISSING = ('<action>No such button.</action><tool_call><function=computer_use><parameter=action>call_user'
                  '</parameter><parameter=text>There is no Approve button; only Submit is visible.</parameter>'
                  '</function></tool_call>')


def png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), "white").save(buf, format="PNG")
    return buf.getvalue()


class FakeClient:
    """OpenAI-like client for the observer: answers by request kind, records every request."""

    def __init__(self, locate=UIMATE_CLICK, describe=None):
        self.requests, self.locate_reply, self.describe_reply = [], locate, describe
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.requests.append(kw)
        system, user = kw["messages"][0]["content"], kw["messages"][1]["content"]
        texts = " ".join(b["text"] for b in user if b["type"] == "text")
        if "computer_use" in system:
            out = self.locate_reply
        elif "Answer its question" in system:
            out = "Member ID: XK-48213"
        else:
            out = self.describe_reply or (REPORT_CHANGE if "CHANGE:" in texts else REPORT)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=out), finish_reason="stop")],
                               usage=None)


class FakePage:
    def __init__(self):
        self.actions = []
        self.page = SimpleNamespace(url="http://localhost:3002/emr")

    def screenshot(self):
        return png()

    def gui(self, name, inp, scale):
        coord = inp.get("coordinate")
        self.actions.append((name, inp, scale(coord) if coord else None))
        return f"{name}-record"


def thinker(replies, client=None):
    client = client or FakeClient()
    ex = oa.ThinkerExecutor("Qwen3.8-27B", "http://x", GUIObserver(client=client), inner_budget=5)
    ex.reset()
    ex.page = FakePage()
    it = iter(replies)

    def call_llm():
        ex.build_messages()  # asserts no images reach the thinker
        ex.stats.append({"seconds": 0.0})
        return next(it)
    ex.call_llm = call_llm
    return ex, client


def call(name, **params):
    body = "".join(f"<parameter={k}>\n{json.dumps(v) if not isinstance(v, str) else v}\n</parameter>\n"
                   for k, v in params.items())
    return f"<tool_call>\n<function={name}>\n{body}</function>\n</tool_call>"


def b64():
    return base64.b64encode(png()).decode()


def test_tools_have_no_coordinates_and_prompt_is_text_only():
    fns = oa.thinker_functions()
    assert {f["function"]["name"] for f in fns} == oa.THINKER_TOOL_NAMES
    assert "coordinate" not in json.dumps(fns)
    assert "chrome_cdp" not in {f["function"]["name"] for f in fns}
    ex, _ = thinker([])
    assert "You cannot see the screen" in ex.system and "Screen coordinates are in a" not in ex.system
    assert "<tools>" in ex.system and '"name": "look"' in ex.system


def test_click_is_grounded_by_the_observer_and_next_report_compares():
    ex, client = thinker([call("click", target='the "Submit" button'), call("done", summary="ok")])
    state = AgentState()
    action, state = ex.run("task", state, b64())
    assert action == "click-record"
    name, inp, px = ex.page.actions[0]
    assert name == "click" and inp["coordinate"] == [412, 870] and px == (527, 627)
    assert ex.last_action == "click on 'the \"Submit\" button'"
    # step 2: the describe request carries the previous screenshot and the last action
    state.step_count = 2
    action, state = ex.run("task", state, b64())
    assert isinstance(action, ExecutorAction)
    describe = [r for r in client.requests if "computer_use" not in r["messages"][0]["content"]][-1]
    images = [b for b in describe["messages"][1]["content"] if b["type"] == "image_url"]
    assert len(images) == 2 and "CHANGE: a dialog opened" in ex.observations[-1]["report"]


def test_target_not_found_is_not_executed_and_thinker_continues():
    ex, _ = thinker([call("click", target="the Approve button"), call("ask", question="What is the member ID?"),
                     call("done", summary="ok")], FakeClient(locate=UIMATE_MISSING))
    action, _ = ex.run("task", AgentState(), b64())
    assert isinstance(action, ExecutorAction) and ex.page.actions == []
    assert "did not find" in ex.calls[0]["result"] and "only Submit is visible" in ex.calls[0]["result"]
    assert ex.calls[1]["result"] == "Observer: Member ID: XK-48213"
    assert ex.observer.usage_totals()["locate_not_found"] == 1


def test_messages_hold_no_images_and_only_recent_observations():
    ex, _ = thinker([])
    for step in range(1, 8):
        ex._user_turn(ex.step_blocks("task", AgentState(step_count=step), b64()), step_start=True)
        ex.history.append({"role": "assistant", "content": "thinking"})
    messages = ex.build_messages()
    texts = [b["text"] for m in messages[1:] if m["role"] == "user" for b in m["content"]]
    assert sum(t.startswith(oa.OBS_OPEN) for t in texts) == 5
    assert texts.count(oa.REMOVED_OBSERVATION_TEXT) == 2
    assert not any(b["type"] == "image_url" for m in messages[1:] if m["role"] == "user" for b in m["content"])


def test_type_and_scroll_inputs():
    ex, _ = thinker([call("type", text="M17.11", target="the Diagnosis code field", overwrite=True)])
    ex.run("task", AgentState(), b64())
    name, inp, _ = ex.page.actions[0]
    assert name == "type" and inp["text"] == "M17.11" and inp["overwrite"] and inp["coordinate"] == [412, 870]
    assert oa.scroll_input("down", 3, (500, 500)) == {"coordinate": [500, 500], "clicks": -3, "shift": False}
    assert oa.scroll_input("right", None, (1, 2))["clicks"] == -oa.SCROLL_DEFAULT


def test_parse_location_and_describe_format():
    assert parse_location(UIMATE_CLICK).coordinate == (412, 870)
    loc = parse_location(UIMATE_MISSING)
    assert loc.coordinate is None and "no Approve button" in loc.note
    assert parse_location("I am not sure").coordinate is None
    assert check_describe(REPORT, False) == [] and check_describe(REPORT, True) == ["CHANGE:"]


def test_describe_retries_a_malformed_report():
    client = FakeClient(describe="Just a page.")
    report = GUIObserver(client=client).describe(b64())
    assert len(client.requests) == 2 and report == "Just a page."


def test_agent_builds_with_observer_executor():
    agent = oa.ObserverPointerHABAgent(observer_url="http://127.0.0.1:8001/v1")
    assert isinstance(agent.executor, oa.ThinkerExecutor) and agent.executor.observer is agent.observer
    assert agent.extra_report()["arm"] == "observer"
    assert oa.AGENT_SPECS[0].name == "pointer-observer"


def hybrid(replies, client=None):
    client = client or FakeClient()
    ex = oa.HybridExecutor("Qwen3.8-27B", "http://x", GUIObserver(client=client), inner_budget=5)
    ex.reset()
    ex.page = FakePage()
    it = iter(replies)

    def call_llm():
        ex.stats.append({"seconds": 0.0})
        return next(it)
    ex.call_llm = call_llm
    return ex, client


def test_hybrid_sees_screenshot_and_report_and_clicks_itself():
    ex, client = hybrid([call("click", coordinate=[100, 200]), call("ask", question="Member ID?"),
                         call("done", summary="ok")])
    names = {f["function"]["name"] for f in ex.functions}
    assert {"click", "screenshot", "chrome_cdp", "look", "ask"} <= names
    assert "GUI observer report" in ex.system and "0-999" in ex.system
    state = AgentState(step_count=1)
    action, state = ex.run("task", state, b64())
    assert action == "click-record" and ex.page.actions[0][1]["coordinate"] == [100, 200]
    assert not any("computer_use" in r["messages"][0]["content"] for r in client.requests)  # no observer grounding
    first = ex.history[0]["content"]
    assert any(b["type"] == "image_url" for b in first) and any(b.get("text", "").startswith(oa.OBS_OPEN) for b in first)
    state.step_count = 2
    action, state = ex.run("task", state, b64())
    assert isinstance(action, ExecutorAction)
    assert ex.observations[-1]["last_action"].startswith("click") and "CHANGE:" in ex.observations[-1]["report"]
    assert any(c["tool"] == "ask" and "XK-48213" in c["result"] for c in ex.calls)


def test_agent_both_view_uses_hybrid():
    agent = oa.ObserverPointerHABAgent(executor_view="both")
    assert isinstance(agent.executor, oa.HybridExecutor) and agent.extra_report()["arm"] == "observer-both"
    with pytest.raises(ValueError):
        oa.ObserverPointerHABAgent(executor_view="nope")


def led(replies, client=None):
    client = client or FakeClient()
    ex = oa.ObserverLedExecutor("Qwen3.8-27B", "http://x", GUIObserver(client=client), inner_budget=5)
    ex.reset()
    ex.page = FakePage()
    it = iter(replies)

    def call_llm():
        ex.stats.append({"seconds": 0.0})
        return next(it)
    ex.call_llm = call_llm
    return ex, client


def test_lead_reads_from_report_and_aims_with_screenshot():
    ex, client = led([call("click", coordinate=[100, 200]), call("chrome_cdp", code="document.title"),
                      call("done", summary="ok")])
    names = {f["function"]["name"] for f in ex.functions}
    assert names == oa.LEAD_TOOL_NAMES and "chrome_cdp" not in names
    assert "UNDERSTAND the page from the observer" in ex.system and "AIM with the screenshot" in ex.system
    assert "0-999" in ex.system and "Examine the screenshot carefully" not in ex.system
    assert "for aiming only" in json.dumps(ex.functions) and "no JavaScript tool" in ex.system
    assert '"name": "chrome_cdp"' not in ex.system.partition("<tools>")[2]
    assert ex.images_to_keep == 1
    state = AgentState(step_count=1)
    action, state = ex.run("task", state, b64())
    assert action == "click-record" and ex.page.actions[0][1]["coordinate"] == [100, 200]
    assert not any("computer_use" in r["messages"][0]["content"] for r in client.requests)  # executor aims itself
    first = ex.history[0]["content"]
    kinds = [b["type"] for b in first]
    obs_at = next(i for i, b in enumerate(first) if b.get("text", "").startswith(oa.OBS_OPEN))
    assert kinds.index("image_url") > obs_at  # report first, screenshot after it
    assert ex.calls[0]["result"] == oa.LEAD_GUI_RESULT_TEXT
    state.step_count = 2
    action, state = ex.run("task", state, b64())  # chrome_cdp refused, then done
    assert isinstance(action, ExecutorAction)
    assert any(c["tool"] == "chrome_cdp" and c["result"].startswith("Error") for c in ex.calls)
    assert ex.observations[-1]["last_action"].startswith("click") and "CHANGE:" in ex.observations[-1]["report"]
    messages = ex.build_messages()
    assert sum(b["type"] == "image_url" for m in messages if m["role"] == "user" for b in m["content"]) == 1


def test_lead_screenshot_tool_sets_the_before_image():
    ex, _ = led([call("screenshot"), call("click", coordinate=[5, 5])])
    ex.run("task", AgentState(step_count=1), "step-shot")
    assert ex.previous_b64 not in (None, "step-shot")  # the fresh screenshot the click was aimed on


def test_agent_lead_view():
    agent = oa.ObserverPointerHABAgent(executor_view="lead")
    assert isinstance(agent.executor, oa.ObserverLedExecutor) and agent.extra_report()["arm"] == "observer-lead"
