"""Benchmark environments built on BrowserGym and Playwright.

    BrowserGymEnv("webarena.310")                          # WebArena (primary)
    BrowserGymEnv("workarena.servicenow.order-ipad-pro")   # WorkArena
    BrowserGymEnv("miniwob.book-flight")                   # MiniWoB++

Requires the benchmark's extra (Python 3.10-3.13) and `playwright install chromium`.
"""

from typing import Any

__all__ = ["BrowserGymEnv"]


def __getattr__(name: str) -> Any:
    # Lazy, so `benchmarks` (task lists, budgets) imports without Playwright and BrowserGym.
    if name == "BrowserGymEnv":
        from ega.envs.browser.env import BrowserGymEnv

        return BrowserGymEnv
    raise AttributeError(name)
