"""Environment interface for EGA.

An environment is the *only* durable source of truth in the EGA architecture:
after an amnesia event the agent knows nothing except the task goal and what it
can observe here.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ega.types import Observation, SituationReport, ToolCall, ToolResult, ToolSpec


class Environment(ABC):
    name: str = "env"

    @property
    @abstractmethod
    def goal(self) -> str:
        """The immutable task specification. It survives every amnesia event."""

    @abstractmethod
    def reset(self, seed: int | None = None) -> Observation:
        """Start a fresh episode and return the initial observation."""

    @abstractmethod
    def tool_specs(self) -> list[ToolSpec]:
        """Actions available to the agent (model-agnostic)."""

    @abstractmethod
    def execute(self, call: ToolCall) -> ToolResult:
        """Apply an action and return what the agent sees as a result."""

    @abstractmethod
    def observe(self) -> Observation:
        """Return the current screen without changing anything."""

    def is_read_only(self, call: ToolCall) -> bool:
        for spec in self.tool_specs():
            if spec.name == call.name:
                return spec.read_only
        return False

    def config(self) -> dict[str, Any]:
        """Everything needed to rebuild this environment exactly (recorded in traces)."""
        return {}

    # Change detection (optional; feeds Adaptive Epistemic Forgetting)

    def view(self, call: ToolCall, result: ToolResult) -> tuple[str, str] | None:
        """Name the view a successful read-only call showed, as (key, content).

        Two reads with the same key must show the same content unless the world
        changed in between, so leave out anything the read itself varies (a window
        title holding the path the agent typed, a clock). None: not tracked.
        """
        return None

    def mutation_scope(self, call: ToolCall) -> tuple[str, ...] | None:
        """View-key prefixes an action may change. None: it may change any view."""
        return None

    @property
    def done(self) -> bool:
        """True once the environment has ended the episode itself (e.g. a benchmark task
        that finishes on submit). The runner stops and executes nothing further."""
        return False

    # Final answers (optional; for tasks graded on what the agent says at the end)

    @property
    def answer_spec(self) -> str | None:
        """For a task graded on a final answer, what that answer is (shown to the agent).

        The agent then gives it in task_complete, and the runner passes the answer of
        the accepted claim to `submit`, so it reaches the grader only after any
        completion check. None: the task takes no final answer."""
        return None

    def submit(self, answer: str) -> None:
        """Hand the final answer of an accepted completion claim to the task's grader."""

    def close(self) -> None:
        """Release external resources (browsers, servers). Evaluation hooks keep working."""

    def __enter__(self) -> "Environment":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def tick(self, step: int) -> list[str]:
        """Advance exogenous dynamics after `step` environment actions.

        Returns human-readable descriptions of anything that changed (for logs
        only; the agent is never told).
        """
        return []

    # Evaluation hooks (never shown to the agent)

    def is_success(self) -> bool | None:
        """Ground-truth task success, or None if the environment can't tell."""
        return None

    def progress(self) -> dict[str, Any]:
        """Ground-truth progress metrics for evaluation."""
        return {}

    def score_report(self, report: SituationReport, since_step: int | None = None) -> dict[str, Any]:
        """Compare an agent's situation report against ground truth.

        `since_step` is the environment step at which the reporting epoch began, so
        claims invalidated by changes made after the agent looked can be told apart.
        """
        return {}
