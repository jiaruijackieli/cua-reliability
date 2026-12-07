"""Test doubles for the runner: a deterministic checklist environment and an agent that
solves it from the true state.

Neither is a benchmark or a model of any agent. They exist so tests can run whole
episodes (reconstruction, verification, triggers, change detection) offline.
"""

from __future__ import annotations

from ega.agents.base import Agent
from ega.envs.base import Environment
from ega.memory import EpochSeed
from ega.prompts import REPORT_SITUATION, TASK_COMPLETE
from ega.types import AgentTurn, Observation, ToolCall, ToolResult, ToolSpec

ITEM = {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"],
        "additionalProperties": False}
EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}
READ_ONLY = {"look", "open_item"}


class Checklist(Environment):
    """Tick every item. `reverts` maps an environment step to an item someone else
    unticks after that step (deferred until it is ticked)."""

    name = "checklist"

    def __init__(self, n: int = 3, done: tuple[str, ...] = (), reverts: dict[int, str] | None = None,
                 answer_spec: str | None = None):
        self.items = [chr(ord("a") + i) for i in range(n)]
        self.initial = set(done)
        self.reverts = dict(reverts or {})
        self._answer_spec = answer_spec
        self.reset()

    @property
    def goal(self) -> str:
        return f"Tick every item on the checklist: {', '.join(self.items)}."

    def reset(self, seed: int | None = None) -> Observation:
        self.ticked = set(self.initial)
        self.pending: list[str] = []
        self.fired: list[str] = []
        self.submitted: list[str] = []
        self.screen = self._list()
        return self.observe()

    def _list(self) -> str:
        return "Checklist: " + ", ".join(f"{i} [{'x' if i in self.ticked else ' '}]" for i in self.items)

    def observe(self) -> Observation:
        return Observation(text=self.screen)

    def tool_specs(self) -> list[ToolSpec]:
        return [ToolSpec("look", "Show the checklist.", EMPTY, read_only=True),
                ToolSpec("open_item", "Show one item.", ITEM, read_only=True),
                ToolSpec("tick", "Tick an item.", ITEM),
                ToolSpec("untick", "Untick an item.", ITEM)]

    def execute(self, call: ToolCall) -> ToolResult:
        item = call.input.get("item")
        if call.name != "look" and item not in self.items:
            return ToolResult(call.id, f"Error: no item {item!r}", is_error=True)
        if call.name == "look":
            self.screen = self._list()
        elif call.name == "open_item":
            self.screen = f"Item {item}: {'ticked' if item in self.ticked else 'not ticked'}"
        elif call.name in ("tick", "untick"):
            (self.ticked.add if call.name == "tick" else self.ticked.discard)(item)
            self.screen = f"{call.name}: {item}"
        else:
            return ToolResult(call.id, f"Error: unknown tool {call.name!r}", is_error=True)
        return ToolResult(call.id, self.screen)

    def tick(self, step: int) -> list[str]:
        if step in self.reverts:
            self.pending.append(self.reverts[step])
        events = []
        for item in list(self.pending):
            if item in self.ticked:
                self.ticked.discard(item)
                self.pending.remove(item)
                events.append(f"revert {item}")
        self.fired += events
        return events

    def view(self, call: ToolCall, result: ToolResult) -> tuple[str, str] | None:
        return ("list", result.text) if call.name == "look" else (f"item:{call.input['item']}", result.text)

    def mutation_scope(self, call: ToolCall) -> tuple[str, ...] | None:
        return ("list", f"item:{call.input.get('item')}")

    @property
    def answer_spec(self) -> str | None:
        return self._answer_spec

    def submit(self, answer: str) -> None:
        self.submitted.append(answer)

    def is_success(self) -> bool:
        return self.ticked == set(self.items)

    def progress(self) -> dict:
        return {"fraction": len(self.ticked) / len(self.items)}


class ChecklistOracle(Agent):
    """Looks once when reconstructing, then ticks whatever the true state says is left."""

    def __init__(self, env: Checklist):
        self.env = env
        self._ids = 0
        self.reconstructing = False

    def _call(self, name: str, **inp) -> ToolCall:
        self._ids += 1
        return ToolCall(f"oracle_{self._ids}", name, inp)

    def begin_epoch(self, seed: EpochSeed) -> None:
        self.reconstructing = seed.reconstruct

    def act(self, results: list[ToolResult], note: str | None = None) -> AgentTurn:
        if self.reconstructing:
            self.reconstructing = False
            report = self._call(REPORT_SITUATION, completed=[], remaining=[], current_state="",
                                uncertainties=[], next_step="")
            return AgentTurn(calls=[self._call("look"), report])
        left = [i for i in self.env.items if i not in self.env.ticked]
        if left:
            return AgentTurn(calls=[self._call("tick", item=left[0])])
        return AgentTurn(calls=[self._call(TASK_COMPLETE, summary="done")])
