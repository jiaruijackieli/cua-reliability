"""Stress, protocol, and invariant tests.

* An API-faithful fake client validates every Chat Completions request the
  ChatAgent sends (message order, tool_call/tool message pairing, valid JSON
  arguments, no empty or reasoning-laden messages) while a random "model" drives
  full episodes under every policy.
* Fuzzing checks runner invariants that the architecture depends on - above all
  that nothing state-changing ever executes during reconstruction.
* Determinism, budgets and the completion protocol.
"""

import json
import random
from types import SimpleNamespace

import pytest

from ega.agents.base import Agent
from ega.agents.chat import ChatAgent, ChatConfig
from ega.memory import make_policy
from ega.prompts import (BLOCKED_IN_RECONSTRUCTION, BUDGET_EXHAUSTED, CHECKPOINT, HALTED,
                         REPORT_SITUATION, SUMMARY_REQUEST, TASK_COMPLETE, TRUNCATED)
from ega.runner import EpisodeRunner, RunConfig
from ega.types import AgentTurn, ToolCall
from tests.fakes import READ_ONLY, Checklist, ChecklistOracle

POLICIES = ["full", "window", "summary", "ega", "ega+hint", "ega-noverify", "aef", "aef-noverify"]
TRIGGERS = "interval:3,actions:7,error:2,stall:3,context:4000,checkpoint"
NOT_RUN = (BLOCKED_IN_RECONSTRUCTION, HALTED, BUDGET_EXHAUSTED, TRUNCATED)


# fake API


class ProtocolError(AssertionError):
    pass


def validate_request(req: dict) -> None:
    """Reject requests an OpenAI-compatible server would reject (or mis-render)."""
    msgs = req["messages"]
    if len(msgs) < 2 or msgs[0]["role"] != "system" or msgs[1]["role"] != "user":
        raise ProtocolError("must open with a system message and a user message")
    if msgs[-1]["role"] not in ("user", "tool"):
        raise ProtocolError("last message must be a user or tool message")
    tools = {t["function"]["name"] for t in req["tools"]}
    for i, m in enumerate(msgs):
        role, content = m["role"], m.get("content")
        prev = msgs[i - 1]["role"] if i else None
        if i and role == "system":
            raise ProtocolError(f"system message after the start (message {i})")
        if role in ("user", "tool") and (not isinstance(content, str) or not content):
            raise ProtocolError(f"empty {role} message (message {i})")
        if role == prev and role in ("user", "assistant"):
            raise ProtocolError(f"consecutive {role} messages (message {i})")
        if role == "tool" and prev not in ("assistant", "tool"):
            raise ProtocolError(f"stray tool message (message {i})")
        if role != "assistant":
            continue
        calls = m.get("tool_calls") or []
        if not content and not calls:
            raise ProtocolError(f"empty assistant message (message {i})")
        if content and "<think>" in content:
            raise ProtocolError(f"reasoning left in the history (message {i})")
        for c in calls:
            if c["function"]["name"] not in tools:
                raise ProtocolError(f"call to undeclared tool {c['function']['name']}")
            if not isinstance(json.loads(c["function"]["arguments"]), dict):
                raise ProtocolError("arguments must be a JSON object")
        answers = msgs[i + 1: i + 1 + len(calls)]
        if [a["role"] for a in answers] != ["tool"] * len(calls):
            raise ProtocolError(f"every tool call needs a tool message (message {i})")
        if [a["tool_call_id"] for a in answers] != [c["id"] for c in calls]:
            raise ProtocolError(f"tool message ids do not match the calls (message {i})")
        nxt = msgs[i + 1 + len(calls)] if len(msgs) > i + 1 + len(calls) else None
        if nxt is not None and nxt["role"] == "tool":
            raise ProtocolError(f"stray tool message after message {i}")


def _response(content=None, tool_calls=None, finish="stop"):
    message = SimpleNamespace(content=content, tool_calls=tool_calls, refusal=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)],
                           usage=SimpleNamespace(prompt_tokens=150, completion_tokens=20))


class RandomModelClient:
    """Fake client: validates every request, answers like a chaotic model."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.n = 0
        self.requests = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _id(self):
        self.n += 1
        return f"call_{self.n:05d}"
    def _random_call(self, tool_names):
        rng = self.rng
        name = rng.choice(tool_names)
        item = lambda: {"item": rng.choice("abcdz")}  # noqa: E731
        inp = {
            "look": dict,
            "open_item": item,
            "tick": item,
            "untick": item,
            REPORT_SITUATION: lambda: {"completed": [{"item": "a ticked", "evidence": "x"}],
                                       "remaining": [], "current_state": "", "uncertainties": [],
                                       "next_step": ""},
            TASK_COMPLETE: lambda: {"summary": "done"},
            CHECKPOINT: lambda: {"milestone": "m"},
        }[name]()
        return SimpleNamespace(id=self._id(), name=name, input=inp)

    def _create(self, **req):
        validate_request(req)
        self.requests += 1
        last = req["messages"][-1]
        if last["role"] == "user" and SUMMARY_REQUEST in last["content"]:
            return _response("<think>sum up</think>summary: who knows")
        names = [t["function"]["name"] for t in req["tools"]]
        r = self.rng.random()
        if r < 0.03:  # an empty response
            return _response()
        if r < 0.08:  # text only, no tool call
            return _response("hmm")
        calls = [SimpleNamespace(id=c.id, type="function",
                                 function=SimpleNamespace(name=c.name, arguments=json.dumps(c.input)))
                 for c in (self._random_call(names) for _ in range(self.rng.randint(1, 4)))]
        if r < 0.12:  # malformed arguments
            calls[0].function.arguments = '{"item": "'
        elif r < 0.16:  # valid JSON that breaks the schema
            calls[0].function.arguments = json.dumps({"completed": ["x"], "item": 3})
        content = "<think>planning</think>" if r < 0.5 else None
        return _response(content, calls, "length" if r > 0.97 else "tool_calls")


# invariant checks


def check_trace_invariants(path, max_env_steps):
    events = [json.loads(line) for line in open(path)]
    end = events[-1]
    assert end["type"] == "episode_end"
    assert end["env_steps"] <= max_env_steps
    starts = [e for e in events if e["type"] == "epoch_start"]
    assert len(starts) == end["epochs"] == len(end["resets"]) + 1
    in_recon = False
    turns_seen = 0
    for e in events:
        if e["type"] == "epoch_start":
            in_recon = e["kind"] == "amnesia"
        elif e["type"] == "reconstruction_abandoned":
            in_recon = False
        elif e["type"] == "turn":
            turns_seen += 1
            assert len(e["calls"]) == len(e["results"])
            for c, r in zip(e["calls"], e["results"]):
                if c["name"] == REPORT_SITUATION:
                    in_recon = False
                elif in_recon and c["name"] not in READ_ONLY:
                    # the core EGA guarantee: nothing state-changing runs before the report
                    assert r["is_error"] and r["text"] in NOT_RUN, (c, r)
    assert turns_seen == end["turns"]
    return end


# tests


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("seed", range(6))
def test_chat_agent_protocol_under_random_model(policy, seed, tmp_path):
    env = Checklist(n=4, reverts={3: "a", 6: "b", 9: "c"})
    client = RandomModelClient(seed)
    agent = ChatAgent(ChatConfig(), client=client)
    trace = tmp_path / "t.jsonl"
    cfg = RunConfig(max_env_steps=60, max_turns=80, raise_errors=True)
    res = EpisodeRunner(env, agent, make_policy(policy, triggers=TRIGGERS), cfg, trace).run(seed)
    end = check_trace_invariants(trace, cfg.max_env_steps)
    assert client.requests >= res.turns
    assert res.input_tokens == 150 * client.requests  # summaries are billed too
    assert end["termination"] in {"step_limit", "turn_limit", "claimed_complete", "agent_stopped",
                                  "unverified_claim"}


class FuzzAgent(Agent):
    """Random agent that ignores phases entirely - the runner must enforce them."""

    def __init__(self, seed):
        self.client = RandomModelClient(seed)

    def begin_epoch(self, seed):
        pass

    def act(self, results, note=None):
        names = [t["function"]["name"] for t in self.tools]
        calls = [self.client._random_call(names) for _ in range(self.client.rng.randint(0, 5))]
        return AgentTurn(calls=[ToolCall(c.id, c.name, c.input) for c in calls], input_tokens=1)


@pytest.mark.parametrize("policy", POLICIES)
def test_runner_fuzz_invariants(policy, tmp_path):
    for seed in range(25):
        env = Checklist(n=5, reverts={3: "a", 6: "b", 9: "c"})
        trace = tmp_path / f"{seed}.jsonl"
        cfg = RunConfig(max_env_steps=80, max_turns=120, raise_errors=True)
        EpisodeRunner(env, FuzzAgent(seed), make_policy(policy, triggers=TRIGGERS), cfg, trace).run(seed)
        check_trace_invariants(trace, cfg.max_env_steps)
        assert 0 <= env.progress()["fraction"] <= 1


def test_step_budget_is_enforced_within_a_batched_turn():
    class Batcher(Agent):
        def begin_epoch(self, seed):
            pass

        def act(self, results, note=None):
            return AgentTurn(calls=[ToolCall(str(i), "look", {}) for i in range(10)])

    env = Checklist()
    res = EpisodeRunner(env, Batcher(), make_policy("full"),
                        RunConfig(max_env_steps=15, raise_errors=True)).run(0)
    assert res.env_steps == 15 and res.termination == "step_limit"


def test_truncated_turn_is_not_executed():
    class Truncated(Agent):
        def __init__(self):
            self.seen = []

        def begin_epoch(self, seed):
            pass

        def act(self, results, note=None):
            self.seen.append(results)
            if len(self.seen) == 1:
                return AgentTurn(calls=[ToolCall("x", "untick", {"item": "a"})], stop_reason="max_tokens")
            return AgentTurn(calls=[ToolCall("d", TASK_COMPLETE, {"summary": ""})])

    env = Checklist(n=2, done=("a",))
    agent = Truncated()
    EpisodeRunner(env, agent, make_policy("full"), RunConfig(raise_errors=True)).run(0)
    assert env.ticked == {"a"}
    assert agent.seen[1][0].is_error and "cut off" in agent.seen[1][0].text


@pytest.mark.parametrize("policy", POLICIES)
def test_runs_are_deterministic(policy):
    def once():
        env = Checklist(n=6, reverts={2: "a", 5: "b"})
        r = EpisodeRunner(env, ChecklistOracle(env), make_policy(policy),
                          RunConfig(raise_errors=True)).run(11).to_dict()
        r.pop("seconds")
        return r

    assert once() == once()


def test_policies_tool_lists_are_stable_across_epochs():
    """The tool list may differ between policies but never within a run (cache + thinking validity)."""
    for policy in POLICIES:
        env = Checklist(reverts={3: "a"})
        client = RandomModelClient(1)
        seen = []
        orig = client._create

        def spy(**req):
            seen.append((json.dumps(req["tools"], sort_keys=True), json.dumps(req["messages"][0])))
            return orig(**req)

        client.chat = SimpleNamespace(completions=SimpleNamespace(create=spy))
        EpisodeRunner(env, ChatAgent(ChatConfig(), client=client), make_policy(policy, triggers=TRIGGERS),
                      RunConfig(max_env_steps=40, raise_errors=True)).run(1)
        assert len(set(seen)) == 1, policy


def test_window_policy_carries_last_k_turns_not_calls():
    class Batcher(Agent):
        def __init__(self):
            self.seeds = []
            self.i = 0

        def begin_epoch(self, seed):
            self.seeds.append(seed)

        def act(self, results, note=None):
            self.i += 1
            return AgentTurn(calls=[ToolCall(f"{self.i}-{j}", "look", {}) for j in range(3)])

    agent = Batcher()
    env = Checklist()
    EpisodeRunner(env, agent, make_policy("window", window=2),
                  RunConfig(max_env_steps=30, raise_errors=True)).run(0)
    carried = agent.seeds[2].carried_turns  # epoch 1 held turns 3-4 (after carrying 1-2)
    assert len(carried) == 6  # 2 turns x 3 calls
    assert {c.id.split("-")[0] for c, _ in carried} == {"3", "4"}


def test_actions_trigger_counts_environment_actions():
    from ega.memory import EpochState, EveryNActions

    st = EpochState(index=0, act_turns=1, act_env_steps=7)
    assert EveryNActions(7).check(st) and not EveryNActions(8).check(st)


# regressions for bugs found earlier


class Script(Agent):
    def __init__(self, turns, summary=""):
        self.turns, self.seeds, self.received, self.summary = list(turns), [], [], summary

    def begin_epoch(self, seed):
        self.seeds.append(seed)

    def act(self, results, note=None):
        self.received.append((results, note))
        return AgentTurn(calls=self.turns.pop(0) if self.turns else [])


def _report(i="r"):
    return ToolCall(i, REPORT_SITUATION, {"completed": [], "remaining": [], "current_state": "",
                                          "uncertainties": [], "next_step": ""})


def _done(i):
    return ToolCall(i, TASK_COMPLETE, {"summary": ""})


def test_completion_is_never_accepted_unverified():
    flip = lambda k: ToolCall(f"a{k}", "tick" if k % 2 else "untick", {"item": "a"})  # noqa: E731
    turns = [[_report("r0")], [_done("c0")]]
    for k in range(1, 4):  # every verification epoch changes something and claims again
        turns += [[_report(f"r{k}")], [flip(k), _done(f"c{k}")]]
    env = Checklist(n=1)
    res = EpisodeRunner(env, Script(turns), make_policy("ega", triggers="interval:50"),
                        RunConfig(max_completion_checks=2, raise_errors=True)).run(0)
    assert res.termination == "unverified_claim"
    assert not res.claimed_complete and res.verified is False and not res.false_completion


def test_verified_flag_set_when_fresh_context_confirms():
    turns = [[_report("r0")], [_done("c0")], [_report("r1")], [_done("c1")]]
    res = EpisodeRunner(Checklist(n=1), Script(turns),
                        make_policy("ega", triggers="interval:50"), RunConfig(raise_errors=True)).run(0)
    assert res.claimed_complete and res.verified is True


@pytest.mark.parametrize("policy", ["full", "summary", "ega-noverify"])
def test_task_complete_after_failed_action_in_same_turn_is_halted(policy):
    bad = ToolCall("m", "tick", {"item": "nope"})
    turns = [[_report()], [bad, _done("c")], [_done("c2")]]
    agent = Script(turns)
    res = EpisodeRunner(Checklist(n=1), agent, make_policy(policy, triggers="interval:50"),
                        RunConfig(raise_errors=True)).run(0)
    first_claim = [r for results, _ in agent.received for r in results if r.call_id == "c"][0]
    assert first_claim.text == HALTED
    assert res.turns >= 3  # the episode continued past the halted claim


def test_chat_agent_survives_empty_response():
    from tests.test_ega import FakeClient, FakeScreen, _call, _resp

    client = FakeClient([
        _resp(),  # no content and no tool calls
        _resp(_call("t1", TASK_COMPLETE, {"summary": "x"})),
    ])
    orig = client._create

    def checked(**req):
        validate_request(req)
        return orig(**req)

    client.chat.completions.create = checked
    res = EpisodeRunner(FakeScreen(), ChatAgent(ChatConfig(), client=client), make_policy("full"),
                        RunConfig(raise_errors=True)).run()
    assert res.claimed_complete
    roles = [m["role"] for m in client.requests[1]["messages"]]  # deep-copied at send time
    assert roles == ["system", "user"]  # the nudge was merged into the pending user turn


def test_summary_request_disables_tool_calls():
    from tests.test_ega import FakeClient, _call, _resp

    client = FakeClient([
        _resp(_call("t1", "look", {})),
        _resp(content="<think>what did I do</think>my summary"),
        _resp(_call("t2", TASK_COMPLETE, {"summary": "x"})),
    ])
    agent = ChatAgent(ChatConfig(), client=client)
    res = EpisodeRunner(Checklist(n=1), agent, make_policy("summary", triggers="interval:1"),
                        RunConfig(raise_errors=True)).run(0)
    summary_req = client.requests[1]
    assert summary_req["tool_choice"] == "none"
    assert "tool_choice" not in client.requests[0]
    carried = client.requests[2]["messages"][1]["content"]
    assert "my summary" in carried and "what did I do" not in carried
    assert res.input_tokens == 3 * 10


def test_hint_is_withheld_from_verification_epochs():
    turns = [[_report("r0")], [_done("c0")], [_report("r1")], [_done("c1")]]
    agent = Script(turns)
    EpisodeRunner(Checklist(n=1), agent, make_policy("ega+hint", triggers="interval:50"),
                  RunConfig(raise_errors=True)).run(0)
    assert agent.seeds[1].reason == "verify_completion" and agent.seeds[1].carried_text == ""


def test_reconstruction_errors_do_not_count_toward_error_trigger():
    missing = ToolCall("o", "open_item", {"item": "missing"})
    bad_tick = ToolCall("m", "tick", {"item": "missing"})
    turns = [[missing, _report()], [bad_tick], [ToolCall("v", "look", {})], [_done("c")]]
    res = EpisodeRunner(Checklist(n=1), Script(turns),
                        make_policy("ega-noverify", triggers="error:2"), RunConfig(raise_errors=True)).run(0)
    assert not res.resets  # one act-phase error turn is not two
