"""BrowserGymEnv: a WebArena, WorkArena or MiniWoB++ task as an EGA environment.

One adapter serves every benchmark, so agents see one observation and action format
everywhere and results are comparable across them. Rewards come from each task's
official evaluator, unchanged.

Observation: the page's accessibility tree with BrowserGym element ids, plus
optionally a screenshot. Every tool result carries the page as it is after the
action, so what accumulates in an agent's history is what it actually saw.

Read-only enforcement: observation tools run behind a network guard. It aborts any
request that would change server state where the benchmark makes that visible
(WebArena: every non-GET request but GraphQL queries), and otherwise any form
submission, so observation tools don't change anything server-side.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
from typing import Any, Literal
from urllib.parse import urlsplit

import gymnasium as gym
import playwright.sync_api
from browsergym.core.action.highlevel import HighLevelActionSet
from browsergym.core.action.utils import get_elem_by_bid
from browsergym.utils.obs import flatten_axtree_to_str

from ega.envs.base import Environment
from ega.envs.browser import benchmarks
from ega.envs.browser.tools import BY_NAME, NotALink, tools_for
from ega.types import Observation, ToolCall, ToolResult, ToolSpec

ObsMode = Literal["axtree", "screenshot", "both"]
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

_HREF_JS = "e => { const a = e.closest('a[href]'); return a ? a.href : null; }"
_MUTATION = re.compile(r"(?:^|[}\s])mutation\b")


def is_write(method: str, url: str, post_data: str | None) -> bool:
    """Whether a request may change server state. GraphQL queries are reads although
    they are POSTs (GitLab renders its pages with them); anything unparseable counts
    as a write."""
    if method in SAFE_METHODS:
        return False
    if not urlsplit(url).path.endswith("/graphql"):
        return True
    try:
        body = json.loads(post_data or "")
    except ValueError:
        return True
    ops = body if isinstance(body, list) else [body]
    return not all(isinstance(op, dict) and isinstance(op.get("query"), str) and not _MUTATION.search(op["query"])
                   for op in ops)


class BrowserGymEnv(Environment):
    def __init__(self, task: str, *, seed: int = 0, task_kwargs: dict[str, Any] | None = None,
                 obs: ObsMode = "axtree", headless: bool = True, max_page_chars: int = 24_000,
                 pre_observation_delay: float | None = None, gym_kwargs: dict[str, Any] | None = None,
                 reset_instance: bool = False):
        self.task_id = task
        self.name = task
        self._seed = seed
        self.task_kwargs = dict(task_kwargs or {})
        self.obs_mode = obs
        self.headless = headless
        self.max_page_chars = max_page_chars
        # Restore the benchmark's shared instance before every episode (WebArena tasks
        # graded on the sites' state; see benchmarks.webarena_changes_state).
        self.reset_instance = reset_instance
        self.family = benchmarks.prepare(task)
        self.tools = tools_for(self.family.subsets)
        self._tool_names = {t.name for t in self.tools}
        # A final answer is sent as a chat message even where the agent has no chat tool.
        subsets = list(self.family.subsets)
        if self.family.answer is not None and "chat" not in subsets:
            subsets.append("chat")
        self._action_set = HighLevelActionSet(subsets=subsets, strict=True, multiaction=False)
        delay = pre_observation_delay if pre_observation_delay is not None else self.family.pre_observation_delay
        self._gym_kwargs = dict(gym_kwargs or {})
        if delay is not None:
            self._gym_kwargs.setdefault("pre_observation_delay", delay)

        self._env: Any = None
        self._task: Any = None
        self._goal = ""
        self._screen = Observation(text="(browser not started)")
        self._terminated = False
        self._reward = 0.0
        self._task_info: dict[str, Any] = {}
        self._guard = False
        self._writes: list[str] = []  # state-changing requests sent during the current step
        self._blocked: list[str] = []  # ... and those the guard aborted

    # lifecycle

    @property
    def bgym(self) -> Any:
        """The underlying BrowserGym BrowserEnv (unwrapped)."""
        return self._env.unwrapped

    @property
    def task(self) -> Any:
        """The current BrowserGym task object."""
        return self._task

    def reset(self, seed: int | None = None) -> Observation:
        if seed is not None:
            self._seed = seed
        if self.reset_instance:
            if benchmarks.family_name(self.task_id) != "webarena":
                raise ValueError(f"no instance reset for {self.task_id}")
            benchmarks.reset_webarena()
        if self._env is None:
            self._env = gym.make(f"browsergym/{self.task_id}", task_kwargs=self.task_kwargs,
                                 headless=self.headless, action_mapping=self._action_set.to_python_code,
                                 disable_env_checker=True, **self._gym_kwargs)
        obs, _info = self._env.reset(seed=self._seed)
        self._task = self.bgym.task
        # BrowserGym makes a new browser context per reset, so hooks are re-installed.
        self.bgym.context.route("**/*", self._route)
        self._goal = obs["goal"]
        self._terminated = False
        self._reward = 0.0
        self._task_info = {}
        self._screen = self._render(obs)
        return self._screen

    def close(self) -> None:
        if self._env is not None:
            self._env.close()
            self._env = None

    def config(self) -> dict[str, Any]:
        cfg: dict[str, Any] = {"task": self.task_id, "seed": self._seed, "obs": self.obs_mode,
                               "task_kwargs": self.task_kwargs, "reset_instance": self.reset_instance}
        try:
            import browsergym.core
            cfg["browsergym"] = browsergym.core.__version__
        except (ImportError, AttributeError):
            pass
        return cfg

    # environment

    @property
    def goal(self) -> str:
        return self._goal

    @property
    def done(self) -> bool:
        return self._terminated

    def tool_specs(self) -> list[ToolSpec]:
        return [t.spec() for t in self.tools]

    def observe(self) -> Observation:
        # The page as last rendered. A real page doesn't refresh itself either:
        # server-side changes show up only after navigating or reloading.
        return self._screen

    def execute(self, call: ToolCall) -> ToolResult:
        tool = BY_NAME.get(call.name)
        if tool is None or call.name not in self._tool_names:
            return ToolResult(call.id, f"Error: unknown tool {call.name!r}", is_error=True)
        try:
            action = tool.compile(call.input, self._resolve)
        except (NotALink, ValueError, KeyError, playwright.sync_api.Error) as e:
            return self._result(call, f"Error: {e}", is_error=True, mutated=False)

        error = self._step(action, guard=tool.read_only)
        notes = []
        if error:
            notes.append(f"Error: {error}")
        if self._blocked:
            notes.append("Blocked state-changing request(s) from an observation tool: "
                         + ", ".join(self._blocked))
        if self._terminated:
            notes.append("The environment has ended the episode.")
        if tool.read_only:
            mutated: bool | None = False
        elif self.family.writes == "network":
            mutated = bool(self._writes)
        else:
            mutated = None  # unknown (state may be client-side): the runner assumes it did
        return self._result(call, "\n".join(notes), is_error=bool(error), mutated=mutated)

    def _step(self, action: str, guard: bool = False) -> str:
        """Run one BrowserGym action (the task validates after it). Returns its error."""
        self._writes, self._blocked = [], []
        self._guard = guard
        try:
            obs, reward, terminated, truncated, info = self._env.step(action)
        finally:
            self._guard = False
        self._reward = max(self._reward, float(reward))
        self._terminated = bool(terminated or truncated)
        self._task_info = info.get("task_info") or {}
        self._screen = self._render(obs)
        return obs["last_action_error"]

    def _result(self, call: ToolCall, note: str, is_error: bool, mutated: bool | None) -> ToolResult:
        text = f"{note}\n\n{self._screen.text}" if note else (self._screen.text or "")
        return ToolResult(call.id, text, image_png_b64=self._screen.image_png_b64, is_error=is_error,
                          mutated=mutated)

    # final answer

    @property
    def answer_spec(self) -> str | None:
        return self.family.answer

    def submit(self, answer: str) -> None:
        # The benchmark's own stop action: the task grades the answer and ends the episode.
        if self.family.answer is None or self._env is None or self._terminated:
            return
        self._step(f"send_msg_to_user({answer!r})")

    # browser hooks

    def _route(self, route: playwright.sync_api.Route, request: playwright.sync_api.Request) -> None:
        if request.method not in SAFE_METHODS:
            if self.family.writes == "network":
                try:
                    body = request.post_data
                except ValueError:  # not text
                    body = None
                write = is_write(request.method, request.url, body)
            else:
                # Pages read with non-GET requests too; a form submission is what changes things.
                write = request.is_navigation_request()
            label = f"{request.method} {request.url}"
            if write and self._guard:
                self._blocked.append(label)
                if request.is_navigation_request():
                    route.fulfill(status=204)  # cancels the navigation: the page stays as it was
                else:
                    route.abort("blockedbyclient")
                return
            if write:
                self._writes.append(label)
        route.continue_()

    def _resolve(self, what: str, bid: str | None = None) -> str:
        page = self.bgym.page
        if what == "url":
            return page.url
        href = get_elem_by_bid(page, bid).evaluate(_HREF_JS)
        if not href:
            raise NotALink(f"element {bid!r} is not a link; use click to activate it")
        return href

    # observation

    def _render(self, obs: dict[str, Any]) -> Observation:
        text = image = None
        if self.obs_mode in ("axtree", "both"):
            tree = flatten_axtree_to_str(obs["axtree_object"], extra_properties=obs["extra_element_properties"],
                                         with_clickable=True)
            if len(tree) > self.max_page_chars:
                tree = (tree[: self.max_page_chars]
                        + f"\n...[page truncated: {len(tree) - self.max_page_chars} more characters]")
            text = self._header(obs, tree) + f"<page>\n{tree}\n</page>"
        else:
            text = self._header(obs, None) + "(the page is shown in the screenshot)"
        if self.obs_mode in ("screenshot", "both"):
            image = _png_b64(obs["screenshot"])
        digest = hashlib.sha256((obs["url"] + (text or "")).encode()).hexdigest()[:16]
        return Observation(text=text, image_png_b64=image, fingerprint=digest)

    @staticmethod
    def _header(obs: dict[str, Any], tree: str | None) -> str:
        lines = [f"URL: {obs['url']}"]
        urls, titles = obs["open_pages_urls"], obs["open_pages_titles"]
        if len(urls) > 1:
            active = int(obs["active_page_index"][0])
            lines.append("Tabs: " + "; ".join(f"{i}{'*' if i == active else ''} {t}"
                                              for i, t in enumerate(titles)))
        focused = obs["focused_element_bid"]
        if focused and (tree is None or f"[{focused}]" in tree):  # skip the document body
            lines.append(f"Focused element: [{obs['focused_element_bid']}]")
        return "\n".join(lines) + "\n"

    # evaluation

    def is_success(self) -> bool | None:
        if self._task is None:
            return None
        return self._reward >= 1.0

    def progress(self) -> dict[str, Any]:
        p: dict[str, Any] = {"fraction": self._reward, "reward": self._reward, "terminated": self._terminated}
        if self._task_info:
            p["task_info"] = self._task_info
        return p


def _png_b64(pixels: Any) -> str:
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(pixels).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()
