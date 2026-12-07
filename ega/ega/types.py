"""Core data types shared by environments, policies, and the EGA runner."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ToolSpec:
    """A model-agnostic tool definition exposed by an environment or the runner."""

    name: str
    description: str
    input_schema: dict[str, Any]
    # Read-only tools only observe the environment. During EGA reconstruction
    # the agent may call nothing else.
    read_only: bool = False

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]

    def signature(self) -> str:
        return self.name + json.dumps(self.input, sort_keys=True)


@dataclass
class ToolResult:
    call_id: str
    text: str = ""
    image_png_b64: str | None = None
    is_error: bool = False
    executed: bool = False  # set by the runner when the environment actually ran the call
    # Whether the call attempted to change environment state. None = decide from the tool's
    # read_only flag. Environments that can tell (e.g. a click that only followed a link)
    # set it, so a verification epoch that merely navigated still counts as unchanged.
    mutated: bool | None = None


@dataclass
class Observation:
    """What the agent can currently see: rendered screen text and/or a screenshot."""

    text: str | None = None
    image_png_b64: str | None = None
    # Optional coarse identity used for stall detection when raw pixels are too noisy
    # (a ticking clock or blinking cursor would otherwise make every screenshot unique).
    fingerprint: str | None = None

    def digest(self) -> str:
        if self.fingerprint is not None:
            return self.fingerprint
        h = hashlib.sha256()
        h.update((self.text or "").encode())
        h.update((self.image_png_b64 or "").encode())
        return h.hexdigest()[:16]


@dataclass
class AgentTurn:
    """One model response: optional text plus zero or more tool calls."""

    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "tool_use"
    input_tokens: int = 0
    output_tokens: int = 0
    # Approximate size of the model's working context after this turn.
    context_tokens: int = 0


@dataclass
class SituationReport:
    """The agent's reconstruction of where things stand, grounded in observations."""

    completed: list[dict[str, str]]  # [{"item": ..., "evidence": ...}]
    remaining: list[str]
    current_state: str
    uncertainties: list[str]
    next_step: str

    @classmethod
    def from_input(cls, data: dict[str, Any]) -> "SituationReport":
        return cls(
            completed=list(data.get("completed", [])),
            remaining=list(data.get("remaining", [])),
            current_state=str(data.get("current_state", "")),
            uncertainties=list(data.get("uncertainties", [])),
            next_step=str(data.get("next_step", "")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
