"""The benchmarks: WebArena (primary), WorkArena and MiniWoB++, through BrowserGym.

Tasks and evaluators are the official ones, as packaged by BrowserGym: a task id is
BrowserGym's id without the "browsergym/" prefix, e.g. "webarena.310",
"workarena.servicenow.order-ipad-pro", "miniwob.book-flight". The family is the part
before the first dot.

Infrastructure, configured the way each BrowserGym package documents (its package
raises a clear error otherwise):
  webarena   the self-hosted WebArena sites; WA_SHOPPING, WA_SHOPPING_ADMIN, WA_REDDIT,
             WA_GITLAB, WA_WIKIPEDIA, WA_MAP, WA_HOMEPAGE (and WA_FULL_RESET to reset
             the sites between episodes). Tasks graded by the LLM judge
             (fuzzy_match) also need OPENAI_API_KEY.
  workarena  a ServiceNow instance: the gated HuggingFace instance pool
             (HUGGING_FACE_HUB_TOKEN), or SNOW_INSTANCE_URL/_UNAME/_PWD
  miniwob    static HTML: `ega setup miniwob` fetches it and nothing else is needed
"""

from __future__ import annotations

import functools
import importlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

FULL = ("chat", "infeas", "bid", "nav", "tab")

# The MiniWoB++ commit BrowserGym is tested against.
MINIWOB_REPO = "https://github.com/Farama-Foundation/miniwob-plusplus.git"
MINIWOB_COMMIT = "7fd85d71a4b60325c6585396ec4f48377d049838"

WEBARENA_SITES = ("shopping", "shopping_admin", "reddit", "gitlab", "wikipedia", "map")

# What the agent is told about the answer it gives with task_complete on WebArena.
# Mirrors the official WebArena agent prompt, which also asks for "N/A" on
# impossible tasks.
WEBARENA_ANSWER = (
    "Your final answer, which is graded. If the task asks for information, give exactly "
    "that information. If it asks you to do something rather than find something, the "
    "answer can be empty. If the task cannot be done, answer \"N/A\".")


def data_dir() -> Path:
    return Path(os.environ.get("EGA_DATA_DIR", Path.home() / ".cache" / "ega"))


@dataclass(frozen=True)
class Family:
    module: str  # importing it registers the family's tasks with BrowserGym
    subsets: tuple[str, ...]  # BrowserGym action subsets exposed as tools
    # How state changes show up. "network": every server-side change is a non-GET
    # request (apart from GraphQL queries), so the adapter can tell which actions
    # changed something, and observation tools may send no such request. "unknown":
    # pages also use non-GET requests to read (ServiceNow) or keep state client-side
    # (MiniWoB), so every action tool counts as a change and observation tools only
    # may not submit forms.
    writes: Literal["network", "unknown"]
    # The task is graded on an answer given when the agent finishes: it goes in
    # task_complete's `answer`, and the adapter sends it to the task when the claim is
    # accepted. None: no final answer (the task checks the page or the instance).
    answer: str | None = None
    pre_observation_delay: float | None = None  # None = BrowserGym's default (0.5 s)


FAMILIES: dict[str, Family] = {
    # A chat message is WebArena's stop action: the task evaluates the answer and ends
    # the episode. So the agent answers through task_complete, which under EGA a fresh
    # context must confirm first, and never gets the chat tools. "N/A" replaces
    # report_infeasible (BrowserGym grades both as the answer "N/A").
    "webarena": Family("browsergym.webarena", ("bid", "nav", "tab"), "network", answer=WEBARENA_ANSWER),
    # WorkArena tasks validate the instance and end the episode themselves. Compositional
    # tasks may ask for a chat message part-way through, and infeasible ones are graded on
    # report_infeasible's reason, so the chat tools stay.
    "workarena": Family("browsergym.workarena", FULL, "unknown"),
    # MiniWoB ends the episode if the page navigates away, so no navigation tools.
    "miniwob": Family("browsergym.miniwob", ("bid",), "unknown"),
}


def family_name(task_id: str) -> str:
    return task_id.split(".", 1)[0]


def family_of(task_id: str) -> Family:
    name = family_name(task_id)
    if name not in FAMILIES:
        raise ValueError(f"unknown benchmark {name!r} in {task_id!r}; known: {', '.join(FAMILIES)}")
    return FAMILIES[name]


def default_max_steps(task_id: str) -> int:
    """The action budget each benchmark is usually run with."""
    name = family_name(task_id)
    if name == "webarena":
        return 30  # the official WebArena harness (run.py --max_steps)
    if name == "workarena":
        # AgentLab's WorkArena settings: L1 tasks 15, compositional L2/L3 tasks 50
        return 50 if re.search(r"-l[23]$", task_id) else 15
    return 30


def prepare(task_id: str) -> Family:
    """Make `task_id` available to gym.make: configure defaults, import its package."""
    family = family_of(task_id)
    if task_id.startswith("miniwob.") and "MINIWOB_URL" not in os.environ:
        html = miniwob_dir() / "miniwob" / "html" / "miniwob"
        if not html.is_dir():
            raise RuntimeError("MiniWoB++ is not installed: run `ega setup miniwob` "
                               "(or set MINIWOB_URL to an existing checkout's html/miniwob/ URL)")
        os.environ["MINIWOB_URL"] = html.resolve().as_uri() + "/"
    if task_id.startswith("webarena.") and webarena_uses_judge(task_id) and not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError(f"{task_id} is graded by WebArena's LLM judge (fuzzy_match), which calls "
                           "OpenAI's gpt-4-1106-preview: set OPENAI_API_KEY")
    try:
        importlib.import_module(family.module)
    except ImportError as e:
        raise RuntimeError(f"{family.module} is not installed (pip install -e '.[{family_name(task_id)}]'): {e}") from e
    return family


def task_ids(benchmark: str, site: str | None = None) -> list[str]:
    """Every task id of a benchmark (WebArena: optionally only tasks on `site`)."""
    if benchmark == "webarena":
        return [f"webarena.{c['task_id']}" for c in _webarena_configs()
                if site is None or site in c["sites"]]
    if benchmark == "workarena":
        importlib.import_module("browsergym.workarena")
        from browsergym.workarena import workarena_tasks_all

        return list(workarena_tasks_all)
    if benchmark == "miniwob":
        importlib.import_module("browsergym.miniwob")
        from browsergym.miniwob import ALL_MINIWOB_TASKS

        return [cls.get_task_id() for cls in ALL_MINIWOB_TASKS]
    raise ValueError(f"unknown benchmark {benchmark!r}; known: {', '.join(FAMILIES)}")


# WebArena


@functools.cache
def _webarena_configs() -> tuple[dict[str, Any], ...]:
    """The official task configs (URLs left as placeholders)."""
    import importlib.resources

    try:
        import webarena
    except ImportError as e:
        raise RuntimeError(f"WebArena is not installed (pip install -e '.[webarena]'): {e}") from e
    return tuple(json.loads(importlib.resources.files(webarena).joinpath("test.raw.json").read_text()))


def webarena_config(task_id: str) -> dict[str, Any]:
    number = int(task_id.removeprefix("webarena."))
    for config in _webarena_configs():
        if config["task_id"] == number:
            return config
    raise ValueError(f"no WebArena task {task_id!r}")


def webarena_changes_state(task_id: str) -> bool:
    """Graded on the sites' state (program_html), so the task is solved by changing it,
    and a later episode would start from that change unless the sites are reset."""
    return "program_html" in webarena_config(task_id)["eval"]["eval_types"]


def webarena_uses_judge(task_id: str) -> bool:
    return "fuzzy_match" in (webarena_config(task_id)["eval"].get("reference_answers") or {})


def reset_webarena() -> None:
    """Restore every WebArena site to its initial state (BrowserGym's reset server at
    WA_FULL_RESET; takes several minutes)."""
    from browsergym.webarena.instance import WebArenaInstance

    WebArenaInstance().full_reset(skip_if_not_set=False)


def check_webarena() -> list[str]:
    """Check that every WebArena site is reachable. Returns the site URLs."""
    from browsergym.webarena.instance import WebArenaInstance

    instance = WebArenaInstance()
    instance.check_status()
    return [*instance.urls.values(), instance.home_url]


# WorkArena


def check_workarena() -> str:
    """Log in to the ServiceNow instance WorkArena would use. Returns its URL."""
    from browsergym.workarena.api.utils import table_api_call
    from browsergym.workarena.instance import SNowInstance

    instance = SNowInstance()
    table_api_call(instance=instance, table="sys_user", params={"sysparm_limit": 1})
    return instance.snow_url


# MiniWoB


def miniwob_dir() -> Path:
    return data_dir() / "miniwob-plusplus"


def setup_miniwob(target: Path | None = None) -> Path:
    """Clone MiniWoB++ at the pinned commit (idempotent). Returns the checkout path."""
    target = target or miniwob_dir()
    if not (target / ".git").is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--quiet", MINIWOB_REPO, str(target)], check=True)
    subprocess.run(["git", "-C", str(target), "-c", "advice.detachedHead=false", "checkout", "--quiet",
                    MINIWOB_COMMIT], check=True)
    return target
