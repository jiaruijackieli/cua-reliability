"""Agent (policy) interface used by the EGA runner."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ega.memory import EpochSeed
from ega.types import AgentTurn, ToolResult, ToolSpec


class Agent(ABC):
    """A decision-maker whose working context lasts for exactly one epoch.

    The runner calls `begin_epoch` at the start of every context epoch. An agent
    must not carry anything from one epoch into the next except what the seed
    hands it - that is the mechanism the memory policies control.
    """

    def configure(self, system_prompt: str, tools: list[dict[str, Any]],
                  tool_specs: list[ToolSpec]) -> None:
        """Called once per episode with the frozen system prompt and tool list."""
        self.system_prompt = system_prompt
        self.tools = tools
        self.tool_specs = tool_specs

    @abstractmethod
    def begin_epoch(self, seed: EpochSeed) -> None:
        """Discard the working context and start a new one from `seed`."""

    @abstractmethod
    def act(self, results: list[ToolResult], note: str | None = None) -> AgentTurn:
        """Receive the results of the previous turn's calls and decide what to do next."""

    def summarize(self, results: list[ToolResult]) -> AgentTurn:
        """Write a handoff summary of the current context (SummaryCarryover baseline).

        Returns a turn whose `text` is the summary, so its token cost is accounted for.
        """
        return AgentTurn(stop_reason="end_turn")
