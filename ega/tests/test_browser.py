"""The browser adapter and the benchmark definitions.

Tests marked `browser` drive a real headless Chromium against a local test site
(tests/browser_site.py) and are skipped when Chromium isn't installed. The WebArena
config tests read the official task file and need `browsergym-webarena`.
"""

from __future__ import annotations

import re

import pytest

pytest.importorskip("browsergym.core")

from ega.agents.base import Agent
from ega.envs.browser import benchmarks
from ega.envs.browser.benchmarks import Family
from ega.envs.browser.env import is_write
from ega.envs.browser.tools import tools_for
from ega.memory import make_policy
from ega.prompts import BLOCKED_IN_RECONSTRUCTION, REPORT_SITUATION, TASK_COMPLETE
from ega.runner import EpisodeRunner, RunConfig
from ega.types import AgentTurn, ToolCall


def _chromium_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            pw.chromium.launch().close()
        return True
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _chromium_available(), reason="Playwright Chromium not installed")


def bid(text: str, role: str, name: str) -> str:
    m = re.search(rf"\[(\w+)\] {role} '{re.escape(name)}'", text)
    assert m, f"no {role} {name!r} on page:\n{text}"
    return m[1]


def call(name: str, **inp) -> ToolCall:
    return ToolCall(f"c{name}", name, inp)


# benchmarks


def test_families_tools_and_budgets():
    with pytest.raises(ValueError, match="unknown benchmark"):
        benchmarks.family_of("nosuch.task")
    names = lambda task: {t.name for t in tools_for(benchmarks.family_of(task).subsets)}  # noqa: E731
    # WebArena answers through task_complete, so a chat message can't skip the completion check
    assert not {"send_msg_to_user", "report_infeasible"} & names("webarena.310")
    assert benchmarks.family_of("webarena.310").answer and benchmarks.family_of("webarena.310").writes == "network"
    assert {"send_msg_to_user", "report_infeasible", "follow_link"} <= names("workarena.servicenow.create-incident")
    assert "follow_link" not in names("miniwob.click-test")
    assert benchmarks.family_of("workarena.servicenow.create-incident").answer is None
    assert benchmarks.default_max_steps("webarena.1") == 30
    assert benchmarks.default_max_steps("workarena.servicenow.create-incident") == 15
    assert benchmarks.default_max_steps("workarena.servicenow.basic-filter-problems-and-mark-duplicates-small-l2") == 50


def test_graphql_queries_are_reads():
    q = '{"query": "query getIssues { project { issues { nodes { id } } } }"}'
    m = '{"operationName": "x", "query": "fragment F on X { id }\\nmutation createIssue { x }"}'
    assert not is_write("GET", "http://h/a", None)
    assert is_write("POST", "http://h/save", "a=1")
    assert not is_write("POST", "http://h/api/graphql", q)
    assert not is_write("POST", "http://h/api/graphql", f"[{q}, {q}]")
    assert is_write("POST", "http://h/api/graphql", m)
    assert is_write("POST", "http://h/api/graphql", f"[{q}, {m}]")
    assert is_write("POST", "http://h/api/graphql", '{"extensions": {"persistedQuery": {}}}')
    assert is_write("POST", "http://h/api/graphql", "not json")


def test_webarena_task_configs():
    pytest.importorskip("webarena")
    ids = benchmarks.task_ids("webarena")
    assert len(ids) == 812 and ids[0] == "webarena.0"
    gitlab = benchmarks.task_ids("webarena", site="gitlab")
    assert gitlab and all("gitlab" in benchmarks.webarena_config(t)["sites"] for t in gitlab)
    state = [t for t in ids if benchmarks.webarena_changes_state(t)]
    assert len(state) == 411  # the program_html tasks
    assert sum(benchmarks.webarena_uses_judge(t) for t in ids) == 118
    with pytest.raises(ValueError):
        benchmarks.webarena_config("webarena.9999")


def test_webarena_judge_tasks_need_an_openai_key(monkeypatch):
    pytest.importorskip("webarena")
    judged = next(t for t in benchmarks.task_ids("webarena") if benchmarks.webarena_uses_judge(t))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        benchmarks.prepare(judged)


# the adapter


@pytest.fixture
def site_env(monkeypatch):
    """The local test site as a benchmark task: "network" is WebArena-like (writes are
    non-GET requests, graded answer), "unknown" is WorkArena/MiniWoB-like."""
    from ega.envs.browser import BrowserGymEnv

    monkeypatch.setitem(benchmarks.FAMILIES, "egatest", None)
    envs = []

    def make(kind: str):
        writes, answer = ("network", "The answer.") if kind == "network" else ("unknown", None)
        benchmarks.FAMILIES["egatest"] = Family("tests.browser_site", ("bid", "nav", "tab"), writes, answer=answer,
                                                pre_observation_delay=0.2)
        env = BrowserGymEnv(f"egatest.{kind}")
        envs.append(env)
        return env

    yield make
    for env in envs:
        env.close()


@needs_browser
def test_network_writes_decide_what_changed(site_env):
    env = site_env("network")
    home = env.reset(0).text
    site = env.task.site
    assert "URL: http://127.0.0.1:" in home and {s.name: s.read_only for s in env.tool_specs()}["follow_link"]

    r = env.execute(call("follow_link", bid=bid(home, "link", "About")))
    assert not r.is_error and r.mutated is False and "The answer is 42" in r.text
    home = env.execute(call("go_back")).text
    env.execute(call("fill", bid=bid(home, "textbox", "Query"), value="hat"))
    r = env.execute(call("click", bid=bid(home, "button", "Search")))  # a GET form
    assert r.mutated is False and "Results for hat" in r.text
    home = env.execute(call("go_back")).text
    assert env.execute(call("click", bid=bid(home, "button", "Load"))).mutated is False  # GraphQL query
    assert env.execute(call("click", bid=bid(home, "button", "Change"))).mutated is True  # GraphQL mutation
    r = env.execute(call("click", bid=bid(home, "button", "Save")))
    assert r.mutated is True and site.saved == 1 and "Saved: 1" in r.text


@needs_browser
def test_observation_tools_cannot_change_server_state(site_env):
    env = site_env("network")
    home = env.reset(0).text
    site = env.task.site
    r = env.execute(call("hover", bid=bid(home, "link", "ping on hover")))
    assert "Blocked state-changing request(s)" in r.text and "/ping" in r.text and site.posts("/ping") == 0
    r = env.execute(call("hover", bid=bid(home, "link", "submit on hover")))
    assert "Blocked" in r.text and site.saved == 0
    assert r.text.endswith(home.split("\n", 1)[1])  # the blocked submission left the page as it was
    r = env.execute(call("follow_link", bid=bid(home, "button", "Save")))
    assert r.is_error and "not a link" in r.text and r.mutated is False


@needs_browser
def test_unknown_writes_guard_form_submissions_only(site_env):
    env = site_env("unknown")
    home = env.reset(0).text
    site = env.task.site
    # pages may read with POSTs (ServiceNow does), so background requests go through ...
    r = env.execute(call("hover", bid=bid(home, "link", "ping on hover")))
    assert "Blocked" not in r.text and site.posts("/ping") == 1
    # ... but an observation tool still can't submit a form
    r = env.execute(call("hover", bid=bid(home, "link", "submit on hover")))
    assert "Blocked" in r.text and site.saved == 0
    # and every action counts as a possible change
    assert env.execute(call("click", bid=bid(home, "button", "Load"))).mutated is None


class AnswerScript(Agent):
    """Epoch 0 tries to act before reporting (blocked), then claims a wrong answer; the
    verification epoch looks the answer up by observing only and claims the right one."""

    def __init__(self):
        self.epochs = []
        self.blocked = None

    def begin_epoch(self, seed):
        self.epochs.append(seed)
        self.plan = iter(self._verify(seed) if seed.reason == "verify_completion" else self._work(seed))

    def _work(self, seed):
        self.blocked = yield call("click", bid=bid(seed.observation.text, "button", "Save"))
        yield call(REPORT_SITUATION, completed=[], remaining=["find the answer"], current_state="home",
                   uncertainties=[], next_step="answer")
        yield call(TASK_COMPLETE, answer="7")

    def _verify(self, seed):
        about = yield call("follow_link", bid=bid(seed.observation.text, "link", "About"))
        answer = re.search(r"The answer is (\d+)", about.text)[1]
        yield call(REPORT_SITUATION, completed=[{"item": "found the answer", "evidence": about.text[:40]}],
                   remaining=[], current_state="about page", uncertainties=[], next_step="answer")
        yield call(TASK_COMPLETE, answer=answer)

    def act(self, results, note=None):
        try:
            nxt = self.plan.send(results[0]) if results else next(self.plan)
        except StopIteration:
            return AgentTurn(stop_reason="end_turn")
        return AgentTurn(calls=[nxt])


@needs_browser
def test_ega_answer_reaches_the_evaluator_only_after_verification(site_env):
    env = site_env("network")
    agent = AnswerScript()
    res = EpisodeRunner(env, agent, make_policy("ega", triggers="actions:50"), RunConfig(max_env_steps=20)).run(0)
    assert agent.blocked.is_error and agent.blocked.text == BLOCKED_IN_RECONSTRUCTION
    assert [s.reason for s in agent.epochs] == ["start", "verify_completion"]
    # the wrong first answer was never graded; the confirmed one was, and ended the episode
    assert res.termination == "claimed_complete" and res.verified and res.answer == "42"
    assert res.success and res.progress["reward"] == 1.0 and env.done
    assert res.env_steps == 1  # submitting the answer is not an agent action


@needs_browser
def test_full_history_answer_is_graded_directly(site_env):
    env = site_env("network")

    class Answer(Agent):
        def begin_epoch(self, seed):
            pass

        def act(self, results, note=None):
            return AgentTurn(calls=[call(TASK_COMPLETE, answer="7")])

    res = EpisodeRunner(env, Answer(), make_policy("full")).run(0)
    assert res.answer == "7" and res.success is False and res.false_completion and env.done


# MiniWoB


def _miniwob_ready() -> bool:
    import os

    return "MINIWOB_URL" in os.environ or (benchmarks.miniwob_dir() / "miniwob" / "html").is_dir()


@needs_browser
@pytest.mark.skipif(not _miniwob_ready(), reason="MiniWoB++ not set up (ega setup miniwob)")
def test_miniwob_task_ends_the_episode_on_success():
    pytest.importorskip("browsergym.miniwob")
    from ega.envs.browser import BrowserGymEnv

    env = BrowserGymEnv("miniwob.click-test")
    try:
        screen = env.reset(0).text
        assert env.goal == "Click the button." and env.answer_spec is None

        class ClickOnce(Agent):
            def begin_epoch(self, seed):
                self.n = 0

            def act(self, results, note=None):
                self.n += 1
                if self.n == 1:
                    return AgentTurn(calls=[call(REPORT_SITUATION, completed=[], remaining=["click"],
                                                 current_state="", uncertainties=[], next_step="")])
                return AgentTurn(calls=[call("click", bid=bid(screen, "button", "Click Me!")),
                                        call("click", bid=bid(screen, "button", "Click Me!"))])

        res = EpisodeRunner(env, ClickOnce(), make_policy("ega")).run(0)
        assert res.termination == "env_done" and res.success and res.env_steps == 1
    finally:
        env.close()
