import copy
import json
from types import SimpleNamespace

import pytest

from ega.agents.base import Agent
from ega.agents.chat import IMAGE_OMITTED, ChatAgent, ChatConfig, resolve_model, schema_errors
from ega.envs.base import Environment
from ega.memory import (EGA, AnyOf, EpochState, EveryN, FullHistory, OnError, OnStall,
                        SummaryCarryover, make_policy, parse_triggers)
from ega.prompts import REPORT_SITUATION, TASK_COMPLETE
from ega.runner import EpisodeRunner, RunConfig
from ega.types import AgentTurn, Observation, ToolCall, ToolResult, ToolSpec
from tests.fakes import Checklist, ChecklistOracle

# triggers


def test_triggers():
    st = EpochState(index=0, act_turns=8)
    assert EveryN(8).check(st)
    assert not EveryN(9).check(st)
    st.consecutive_error_turns = 2
    assert OnError(2).check(st)
    st2 = EpochState(index=0, act_turns=4, obs_digests=["a"] * 4)
    assert "screen_unchanged" in OnStall(4).check(st2)
    st3 = EpochState(index=0, act_turns=4, obs_digests=list("abcd"), call_sigs=["x"] * 4)
    assert "repeated_action" in OnStall(4).check(st3)
    parsed = parse_triggers("interval:5,error:1,stall:3,context:100,checkpoint")
    assert isinstance(parsed, AnyOf) and len(parsed.triggers) == 5
    with pytest.raises(ValueError):
        parse_triggers("bogus")


# runner


class ScriptedAgent(Agent):
    """Replays a fixed list of turns and records every seed it receives."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.seeds = []
        self.received = []

    def begin_epoch(self, seed):
        self.seeds.append(seed)

    def act(self, results, note=None):
        self.received.append((results, note))
        calls = self.turns.pop(0) if self.turns else [ToolCall("done", TASK_COMPLETE, {"summary": ""})]
        return AgentTurn(calls=calls)

    def summarize(self, results):
        return AgentTurn(text="I believe item a is done.")


def _report_call(i="r"):
    return ToolCall(i, REPORT_SITUATION, {"completed": [], "remaining": [], "current_state": "",
                                          "uncertainties": [], "next_step": ""})


def test_reconstruction_phase_blocks_mutations_until_report():
    env = Checklist(n=1)
    agent = ScriptedAgent([
        [ToolCall("1", "tick", {"item": "a"})],
        [_report_call()],
    ])
    policy = EGA(EveryN(100), verify_completion=False)
    res = EpisodeRunner(env, agent, policy, RunConfig(raise_errors=True)).run(0)
    blocked = agent.received[1][0][0]
    assert blocked.is_error and "reconstruction" in blocked.text
    assert not env.ticked
    assert res.claimed_complete and res.report_scores


def test_ega_epochs_carry_nothing_but_goal_and_screen():
    env = Checklist()
    look = [ToolCall(str(i), "look", {}) for i in range(3)]
    agent = ScriptedAgent([[_report_call()], *[[c] for c in look], [_report_call("r2")]])
    policy = EGA(AnyOf([EveryN(3)]), verify_completion=False)
    EpisodeRunner(env, agent, policy, RunConfig(raise_errors=True)).run(0)
    assert len(agent.seeds) >= 2
    second = agent.seeds[1]
    assert second.kind == "amnesia" and second.reconstruct
    assert second.carried_text == "" and second.carried_turns == []
    assert second.goal == env.goal and second.observation.text


def test_summary_baseline_carries_agent_beliefs():
    env = Checklist()
    agent = ScriptedAgent([[ToolCall(str(i), "look", {})] for i in range(3)])
    EpisodeRunner(env, agent, SummaryCarryover(EveryN(2)), RunConfig(raise_errors=True)).run(0)
    assert agent.seeds[1].kind == "summary"
    assert "item a is done" in agent.seeds[1].carried_text


def test_completion_claim_triggers_amnesic_verification_then_confirms():
    env = Checklist(n=1)
    agent = ScriptedAgent([
        [_report_call()],
        [ToolCall("c1", TASK_COMPLETE, {"summary": "done"})],
        [_report_call("r2")],
        [ToolCall("c2", TASK_COMPLETE, {"summary": "done"})],
    ])
    res = EpisodeRunner(env, agent, EGA(EveryN(100)), RunConfig(raise_errors=True)).run(0)
    assert [r["reason"] for r in res.resets] == ["verify_completion"]
    assert agent.seeds[1].reason == "verify_completion"
    assert res.claimed_complete and res.false_completion  # nothing was actually done


def test_full_history_never_resets():
    env = Checklist()
    agent = ScriptedAgent([[ToolCall(str(i), "look", {})] for i in range(20)])
    res = EpisodeRunner(env, agent, FullHistory(), RunConfig(raise_errors=True)).run(0)
    assert res.epochs == 1 and not res.resets


@pytest.mark.parametrize("policy", ["full", "window", "summary", "ega", "ega+hint", "ega-noverify",
                                    "aef", "aef-noverify"])
@pytest.mark.parametrize("reverts", [{}, {2: "a", 4: "b", 6: "a"}])
def test_full_episodes_finish_under_every_policy(policy, reverts):
    env = Checklist(n=5, reverts=reverts)
    res = EpisodeRunner(env, ChecklistOracle(env), make_policy(policy),
                        RunConfig(max_env_steps=150, raise_errors=True)).run(4)
    assert res.success, res.to_dict()
    assert res.claimed_complete and not res.false_completion
    if policy in ("ega", "aef"):
        assert res.verified


# chat agent


class FakeClient:
    """Records requests and replays canned responses (SDK-shaped namespaces)."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        return self.responses.pop(0)


def _resp(*calls, content=None, finish=None, reasoning=None):
    message = SimpleNamespace(content=content, tool_calls=list(calls) or None, refusal=None,
                              reasoning_content=reasoning)
    finish = finish or ("tool_calls" if calls else "stop")
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)],
                           usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


def _call(id_, name, args):
    raw = args if isinstance(args, str) else json.dumps(args)
    return SimpleNamespace(id=id_, type="function", function=SimpleNamespace(name=name, arguments=raw))


class FakeScreen(Environment):
    """A minimal GUI-like environment: one observation tool and one action."""

    name = "fake_screen"
    goal = "Open the settings app."
    SCREEN = "[desktop] icons: Settings"

    def __init__(self, image=False):
        self.image = image
        self.clicks = 0

    def reset(self, seed=None):
        return self.observe()

    def observe(self):
        if self.image:
            return Observation(image_png_b64="iVBORw0KGgo=")
        return Observation(text=self.SCREEN)

    def tool_specs(self):
        empty = {"type": "object", "properties": {}, "additionalProperties": False}
        click = {"type": "object", "properties": {"coordinate": {"type": "array", "items": {"type": "integer"}}},
                 "required": ["coordinate"], "additionalProperties": False}
        return [ToolSpec("screenshot", "Look at the screen.", empty, read_only=True),
                ToolSpec("left_click", "Click a point.", click)]

    def execute(self, call):
        if call.name == "screenshot":
            obs = self.observe()
            return ToolResult(call.id, obs.text or "", image_png_b64=obs.image_png_b64)
        self.clicks += 1
        return ToolResult(call.id, "OK")


REPORT_INPUT = {"completed": [], "remaining": ["open settings"], "current_state": "desktop",
                "uncertainties": [], "next_step": "click"}


def test_chat_agent_request_shapes_and_fresh_conversation_per_epoch():
    client = FakeClient([
        _resp(_call("t1", "screenshot", {})),
        _resp(_call("t2", REPORT_SITUATION, REPORT_INPUT)),
        _resp(_call("t3", "left_click", {"coordinate": [10, 20]})),
        # after amnesia (interval 1): a brand-new conversation
        _resp(_call("t4", REPORT_SITUATION, REPORT_INPUT)),
        _resp(_call("t5", TASK_COMPLETE, {"summary": "done"})),
    ])
    agent = ChatAgent(ChatConfig(), client=client)
    policy = EGA(EveryN(1), verify_completion=False)
    res = EpisodeRunner(FakeScreen(), agent, policy, RunConfig(raise_errors=True)).run()

    first, second, third, fourth = client.requests[:4]
    assert first["model"] == "qwen3:32b"
    assert not {"reasoning_effort", "temperature", "tool_choice"} & set(first)
    assert all(t["type"] == "function" for t in first["tools"])
    assert {t["function"]["name"] for t in first["tools"]} == {
        "screenshot", "left_click", REPORT_SITUATION, TASK_COMPLETE}
    # system prompt, then the opening message: goal + current screen
    system, opening = first["messages"]
    assert system["role"] == "system" and system["content"] == agent.system_prompt
    assert opening["role"] == "user" and "<goal>" in opening["content"]
    assert FakeScreen.SCREEN in opening["content"]
    # the call is echoed back and answered by a tool message with the same id
    call_msg, result = second["messages"][2:]
    assert call_msg["role"] == "assistant" and call_msg["tool_calls"][0]["id"] == "t1"
    assert json.loads(call_msg["tool_calls"][0]["function"]["arguments"]) == {}
    assert result == {"role": "tool", "tool_call_id": "t1", "content": FakeScreen.SCREEN}
    # append-only within an epoch
    assert second["messages"][:2] == first["messages"]
    assert third["messages"][:4] == second["messages"] and len(third["messages"]) == 6
    # the amnesia epoch starts over from the system prompt and a single user message
    assert len(fourth["messages"]) == 2 and "no memory of prior work" in fourth["messages"][1]["content"]
    # system prompt and tools are frozen across epochs (prefix-cache friendly)
    assert fourth["messages"][0] == first["messages"][0] and fourth["tools"] == first["tools"]
    assert res.claimed_complete and res.epochs == 2


def test_chat_agent_blocked_click_during_reconstruction_is_reported_back():
    client = FakeClient([
        _resp(_call("t1", "left_click", {"coordinate": [1, 1]})),
        _resp(_call("t2", TASK_COMPLETE, {"summary": "x"})),
        _resp(_call("t3", REPORT_SITUATION, REPORT_INPUT)),
        _resp(_call("t4", TASK_COMPLETE, {"summary": "x"})),
    ])
    env = FakeScreen()
    EpisodeRunner(env, ChatAgent(ChatConfig(), client=client), EGA(EveryN(50), verify_completion=False),
                  RunConfig(raise_errors=True)).run()
    blocked = client.requests[1]["messages"][-1]
    assert blocked["role"] == "tool" and blocked["content"].startswith("Error: Blocked")
    assert env.clicks == 0


def test_chat_agent_reports_unparseable_arguments_without_running_them():
    client = FakeClient([
        _resp(_call("t1", "screenshot", {}), _call("t2", "left_click", '{"coordinate": [1, ')),
        _resp(_call("t3", "left_click", "[1, 2]")),
        _resp(_call("t4", TASK_COMPLETE, {"summary": "x"})),
    ])
    env = FakeScreen()
    res = EpisodeRunner(env, ChatAgent(ChatConfig(), client=client), make_policy("full"),
                        RunConfig(raise_errors=True)).run()
    assert env.clicks == 0 and res.claimed_complete
    msgs = client.requests[1]["messages"]
    # history keeps valid JSON (servers re-parse it); both calls are answered, in order
    assert [json.loads(c["function"]["arguments"]) for c in msgs[2]["tool_calls"]] == [{}, {}]
    assert [m["tool_call_id"] for m in msgs[3:]] == ["t1", "t2"]
    assert msgs[3]["content"] == FakeScreen.SCREEN and "not a valid JSON object" in msgs[4]["content"]
    # a turn whose only call was unparseable counts as no tool call: answered, then nudged
    msgs = client.requests[2]["messages"]
    assert msgs[-2]["role"] == "tool" and "not a valid JSON object" in msgs[-2]["content"]
    assert msgs[-1]["role"] == "user" and "No tool was called" in msgs[-1]["content"]


def test_chat_agent_rejects_arguments_that_do_not_match_the_schema():
    # gpt-oss once sent report_situation with plain strings in `completed`, crashing the runner
    bad_report = dict(REPORT_INPUT, completed=["opened settings"])
    client = FakeClient([
        _resp(_call("t1", REPORT_SITUATION, bad_report), _call("t2", "left_click", {"coordinate": "1,2"})),
        _resp(_call("t3", REPORT_SITUATION, REPORT_INPUT)),
        _resp(_call("t4", TASK_COMPLETE, {"summary": "x"})),
    ])
    env = FakeScreen()
    res = EpisodeRunner(env, ChatAgent(ChatConfig(), client=client), EGA(EveryN(50), verify_completion=False),
                        RunConfig(raise_errors=True)).run()
    assert res.claimed_complete and env.clicks == 0 and len(res.report_scores) == 1
    errors = [m["content"] for m in client.requests[1]["messages"][3:5]]
    assert "arguments.completed[0] must be of type object" in errors[0]
    assert "arguments.coordinate must be of type array" in errors[1]


def test_schema_errors():
    schema = {"type": "object", "properties": {"n": {"type": "integer"}, "k": {"enum": ["a", "b"]}},
              "required": ["n"], "additionalProperties": False}
    assert schema_errors({"n": 1, "k": "a"}, schema) == []
    assert schema_errors({"n": True}, schema) == ["arguments.n must be of type integer"]
    assert schema_errors({"k": "c", "x": 1}, schema) == [
        "arguments is missing 'n'", "arguments.k must be one of ['a', 'b']",
        "arguments has unexpected property 'x'"]


@pytest.mark.parametrize("inline", [True, False])
def test_chat_agent_returns_reasoning_in_its_own_field(inline, tmp_path):
    first = (_resp(_call("t1", "screenshot", {}), content="<think>look first</think>Checking.") if inline
             else _resp(_call("t1", "screenshot", {}), content="Checking.", reasoning="look first"))
    client = FakeClient([first, _resp(_call("t2", TASK_COMPLETE, {"summary": "x"}))])
    trace = tmp_path / "t.jsonl"
    EpisodeRunner(FakeScreen(), ChatAgent(ChatConfig(), client=client), make_policy("full"),
                  RunConfig(raise_errors=True), trace).run()
    echoed = client.requests[1]["messages"][2]
    assert echoed["content"] == "Checking." and echoed["reasoning"] == "look first"
    turns = [json.loads(line) for line in trace.read_text().splitlines()]
    text = next(t["text"] for t in turns if t["type"] == "turn")
    assert text == "[thinking] look first\nChecking."


def test_chat_agent_drops_screenshots_for_text_only_models():
    client = FakeClient([_resp(_call("t1", "screenshot", {})),
                         _resp(_call("t2", TASK_COMPLETE, {"summary": "x"}))])
    EpisodeRunner(FakeScreen(image=True), ChatAgent(ChatConfig(), client=client), make_policy("full"),
                  RunConfig(raise_errors=True)).run()
    assert IMAGE_OMITTED in client.requests[0]["messages"][1]["content"]
    assert client.requests[1]["messages"][-1]["content"] == IMAGE_OMITTED


def test_chat_agent_model_aliases_and_request_options():
    assert resolve_model("gpt-oss-20b") == "gpt-oss:20b"
    assert resolve_model("Qwen3-14B") == "qwen3:14b"
    assert resolve_model("qwen3:32b-q8_0") == "qwen3:32b-q8_0"

    def first_request(cfg):
        client = FakeClient([_resp(_call("t", TASK_COMPLETE, {"summary": ""}))])
        EpisodeRunner(FakeScreen(), ChatAgent(cfg, client=client),
                      make_policy("full"), RunConfig(raise_errors=True)).run(0)
        return client.requests[0]

    req = first_request(ChatConfig(model="gpt-oss-20b", reasoning_effort="high", max_tokens=1000))
    assert req["model"] == "gpt-oss:20b" and req["reasoning_effort"] == "high"
    assert req["max_tokens"] == 1000
    req = first_request(ChatConfig(model="qwen3-14b", reasoning_effort="none", temperature=0.7))
    assert req["model"] == "qwen3:14b" and req["temperature"] == 0.7
    assert req["reasoning_effort"] == "none"


def test_reconstruction_without_report_is_abandoned_not_stuck():
    env = Checklist(n=1)
    agent = ScriptedAgent([[ToolCall(str(i), "look", {})] for i in range(6)]
                          + [[ToolCall("c", TASK_COMPLETE, {"summary": ""})]])
    res = EpisodeRunner(env, agent, EGA(EveryN(100), verify_completion=False),
                        RunConfig(reconstruction_budget=2, raise_errors=True)).run(0)
    notes = [n for _, n in agent.received if n]
    assert any("budget" in n for n in notes) and any("without a report" in n for n in notes)
    assert res.claimed_complete


# adaptive epistemic forgetting


from ega.epistemic import Surprise, ViewMemory
from ega.memory import AdaptiveForgetting, EveryNActions, adaptive_triggers, find_trigger


def test_view_memory_flags_only_unexplained_changes():
    vm = ViewMemory()
    assert vm.read("list:1", "a", epoch=0, phase="act", step=1) is None  # first sight
    assert vm.read("list:1", "a", epoch=0, phase="act", step=2) is None  # unchanged
    s = vm.read("list:1", "b", epoch=0, phase="act", step=3)
    assert s and s.live and (s.seen_step, s.step) == (2, 3)
    vm.invalidate(["list:"])  # the agent's own edit explains the next change
    assert vm.read("list:1", "c", epoch=0, phase="act", step=4) is None
    vm.invalidate(["item:"])  # out of scope: doesn't explain a list change
    assert vm.read("list:1", "d", epoch=0, phase="act", step=5)
    inherited = vm.read("list:1", "e", epoch=1, phase="reconstruct", step=6)
    assert inherited and not inherited.live
    vm.invalidate(None)  # unknown scope explains everything
    assert vm.read("list:1", "f", epoch=1, phase="act", step=7) is None


def _drive(trigger, steps, surprise_at=None, reconstructs=False, recon_steps=0):
    """Feed one epoch to a trigger, one acting step per check; return the step it fired at."""
    st = EpochState(index=0, reconstructs=reconstructs, env_steps=recon_steps)
    for a in range(1, steps + 1):
        st.act_turns = st.act_env_steps = a
        st.env_steps = recon_steps + a
        if a == surprise_at:
            st.surprises.append(Surprise("v", 0, "act", a, 0, a - 1))
        if trigger.check(st):
            return a
    return None


def test_adaptive_epoch_follows_square_root_law():
    # No evidence: rate stays near the prior 1/50, R = 6, so a* ~ sqrt(2 * 6 * 50) ~ 24.
    fired = _drive(AdaptiveForgetting(), 200)
    assert 20 <= fired <= 40
    # Costlier stale beliefs or a more volatile prior shorten epochs; costlier
    # reconstruction lengthens them.
    assert _drive(AdaptiveForgetting(cost=4), 200) < fired
    assert _drive(AdaptiveForgetting(alpha=5), 200) < fired
    assert _drive(AdaptiveForgetting(), 200, reconstructs=True, recon_steps=30) > fired


def test_live_surprise_brings_forgetting_forward():
    baseline = _drive(AdaptiveForgetting(), 200)
    assert _drive(AdaptiveForgetting(), 200, surprise_at=5) < baseline
    t = AdaptiveForgetting(surprise_jump=1.0)  # one live surprise is worth a reconstruction
    assert _drive(t, 200, surprise_at=5) == 5
    assert t.evidence == 1 and t.rate > 1 / 50


def test_adaptive_respects_floor_and_cap():
    assert _drive(AdaptiveForgetting(surprise_jump=10.0, min_act_steps=3), 10, surprise_at=1) == 3
    assert _drive(AdaptiveForgetting(beta=1e9, max_act_steps=7), 50) == 7


def test_adaptive_triggers_replace_the_fixed_schedule():
    t = adaptive_triggers("interval:8,actions:30,error:2,stall:4,checkpoint")
    assert isinstance(t.triggers[0], AdaptiveForgetting)  # first, so it sees every turn
    assert not any(isinstance(x, (EveryN, EveryNActions)) for x in t.triggers)
    assert {x.name for x in t.triggers} == {"adaptive", "error", "stall", "checkpoint"}
    assert adaptive_triggers("adaptive:3").triggers[0].cost == 3.0
    p = make_policy("aef", triggers="actions:30,error:2")
    assert p.name == "aef" and p.reconstruct and p.verify_completion
    assert not make_policy("aef-noverify").verify_completion


def test_policy_reuse_starts_each_episode_fresh():
    policy = make_policy("aef")
    aef = find_trigger(policy.trigger, AdaptiveForgetting)
    aef.evidence, aef.exposure = 9.0, 100
    policy.begin_episode()
    assert (aef.evidence, aef.exposure, aef.recon_cost) == (0.0, 0, aef.recon_prior)


def test_runner_detects_a_change_behind_the_agents_back():
    env = Checklist(n=2, done=("a",), reverts={2: "a"})
    look = lambda i: [ToolCall(f"o{i}", "open_item", {"item": "a"})]  # noqa: E731
    agent = ScriptedAgent([look(1), [_report_call()], look(2), look(3)])
    res = EpisodeRunner(env, agent, EGA(EveryN(100), verify_completion=False),
                        RunConfig(raise_errors=True)).run(0)
    # step 2's read is followed by the revert; step 3's read sees the item unticked
    assert res.epistemic["surprises"] == 1 and res.epistemic["live"] == 1


def test_own_actions_never_count_as_surprises():
    env = Checklist(n=2)
    agent = ScriptedAgent([
        [ToolCall("v1", "look", {}), ToolCall("o1", "open_item", {"item": "a"})],
        [_report_call()],
        [ToolCall("t1", "tick", {"item": "a"})],
        [ToolCall("t2", "tick", {"item": "b"})],
        [ToolCall("v2", "look", {}), ToolCall("o2", "open_item", {"item": "a"})],
    ])
    res = EpisodeRunner(env, agent, make_policy("aef-noverify"), RunConfig(raise_errors=True)).run(0)
    assert res.epistemic["surprises"] == 0
    assert set(res.epistemic["schedule"]) >= {"rate", "recon_cost", "optimal_epoch"}


def test_refuted_completion_claims_are_counted_once_per_claim():
    env = Checklist(n=2)
    done = lambda i: [ToolCall(f"c{i}", TASK_COMPLETE, {"summary": ""})]  # noqa: E731
    fix = [ToolCall("a", "tick", {"item": "a"}), ToolCall("b", "tick", {"item": "b"})]
    agent = ScriptedAgent([[_report_call()], done(1), [_report_call("r2")], fix, done(2),
                           [_report_call("r3")], done(3)])
    res = EpisodeRunner(env, agent, make_policy("aef"), RunConfig(raise_errors=True)).run(0)
    assert res.verified and res.success
    assert res.epistemic["refuted_claims"] == 1  # two changes, one refuted claim


def test_aef_learns_from_an_episode_with_changes():
    env = Checklist(n=8, reverts={3: "a", 5: "b", 7: "c", 9: "a"})
    policy = make_policy("aef")
    res = EpisodeRunner(env, ChecklistOracle(env), policy, RunConfig(max_env_steps=200, raise_errors=True)).run(3)
    schedule = res.epistemic["schedule"]
    assert res.success
    assert schedule["exposure"] > 0 and schedule["recon_cost"] != 6.0  # measured, not the prior


# graded answers


def _answer(i, text):
    return ToolCall(i, TASK_COMPLETE, {"answer": text})


def test_task_complete_asks_for_the_answer_when_the_task_grades_one():
    env = Checklist(n=1, answer_spec="The number of items.")
    agent = ScriptedAgent([[_answer("c", "1")]])
    EpisodeRunner(env, agent, make_policy("full"), RunConfig(raise_errors=True)).run(0)
    schema = next(s.input_schema for s in agent.tool_specs if s.name == TASK_COMPLETE)
    assert schema["required"] == ["answer"] and schema["properties"]["answer"]["description"] == "The number of items."
    plain = Checklist(n=1)
    agent = ScriptedAgent([])
    EpisodeRunner(plain, agent, make_policy("full"), RunConfig(raise_errors=True)).run(0)
    assert next(s.input_schema for s in agent.tool_specs if s.name == TASK_COMPLETE)["required"] == ["summary"]
    assert plain.submitted == []  # no graded answer, nothing submitted


def test_answer_is_submitted_once_and_only_after_verification():
    env = Checklist(n=1, answer_spec="anything")
    agent = ScriptedAgent([[_report_call()], [_answer("c1", "first")],
                           [_report_call("r2")], [_answer("c2", "confirmed")]])
    res = EpisodeRunner(env, agent, make_policy("ega", triggers="interval:50"), RunConfig(raise_errors=True)).run(0)
    # the first claim only started a verification epoch; the confirming context's answer is graded
    assert env.submitted == ["confirmed"] and res.answer == "confirmed" and res.verified

    env = Checklist(n=1, answer_spec="anything")
    res = EpisodeRunner(env, ScriptedAgent([[_answer("c", "42")]]), make_policy("full"),
                        RunConfig(raise_errors=True)).run(0)
    assert env.submitted == ["42"] and res.answer == "42"


def test_unverified_claims_are_never_submitted():
    tick = lambda i: ToolCall(f"t{i}", "tick", {"item": "a"})  # noqa: E731
    untick = lambda i: ToolCall(f"u{i}", "untick", {"item": "a"})  # noqa: E731
    turns = [[_report_call("r0")], [_answer("c0", "x")]]
    for k in range(1, 4):  # every verification epoch changes something and claims again
        turns += [[_report_call(f"r{k}")], [(tick if k % 2 else untick)(k), _answer(f"c{k}", "x")]]
    env = Checklist(n=1, answer_spec="anything")
    res = EpisodeRunner(env, ScriptedAgent(turns), make_policy("ega", triggers="interval:50"),
                        RunConfig(max_completion_checks=2, raise_errors=True)).run(0)
    assert res.termination == "unverified_claim" and env.submitted == [] and res.answer is None
