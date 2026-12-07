"""Agent for open-weight models behind an OpenAI-compatible Chat Completions API.

Built for Qwen3-32B, Qwen3-14B, and gpt-oss-20b running locally under Ollama, which
serves an OpenAI-compatible API at http://localhost:11434/v1 (any other compatible
endpoint works too: --base-url or EGA_BASE_URL). One context epoch == one
conversation. Within an epoch the message list is append-only (so server-side prefix
caching stays valid); amnesia simply starts a brand-new conversation from the seed.

Reasoning goes back to the server in each assistant message's `reasoning` field, and
the model's chat template decides what to keep: both Qwen3 and gpt-oss keep it only
for the tool calls since the last user message. gpt-oss calls tools much less
reliably without it.

These models are text-only, so screenshots are dropped and replaced by a short note:
run browser environments with --obs axtree.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

from ega.agents.base import Agent
from ega.memory import EpochSeed
from ega.prompts import SUMMARY_REQUEST, seed_text
from ega.types import AgentTurn, ToolCall, ToolResult

# Short names -> Ollama model tags.
MODEL_ALIASES = {
    "qwen3-32b": "qwen3:32b",
    "qwen3-14b": "qwen3:14b",
    "gpt-oss-20b": "gpt-oss:20b",
}
DEFAULT_MODEL = "qwen3-32b"
DEFAULT_BASE_URL = "http://localhost:11434/v1"  # a local Ollama server

IMAGE_OMITTED = "[screenshot omitted: this model is text-only; use --obs axtree]"
FINISH_REASONS = {"tool_calls": "tool_use", "stop": "end_turn", "length": "max_tokens",
                  "content_filter": "refusal"}
_THINK = re.compile(r"<think>(.*?)(?:</think>|$)", re.S)


def resolve_model(name: str) -> str:
    return MODEL_ALIASES.get(name.lower(), name)


@dataclass
class ChatConfig:
    model: str = DEFAULT_MODEL
    # None: the EGA_BASE_URL environment variable, else a local Ollama server. (Not
    # OPENAI_BASE_URL: WebArena's official LLM judge reads that one, so it must not be
    # pointed at the agent's server.)
    base_url: str | None = None
    # None: EGA_API_KEY, or a placeholder (Ollama needs no key).
    api_key: str | None = None
    max_tokens: int = 8192
    # None: the server's default (Ollama applies the model's own sampling parameters).
    temperature: float | None = None
    # "low", "medium", or "high"; "none" turns Qwen3's thinking off. None: the model's
    # default (thinking on for Qwen3, medium for gpt-oss).
    reasoning_effort: str | None = None


def split_thinking(content: str) -> tuple[str, str]:
    """Separate inline <think>...</think> reasoning (servers without a reasoning parser)."""
    if "</think>" in content and "<think>" not in content:  # the template opened the block
        content = "<think>" + content
    thoughts = [m.strip() for m in _THINK.findall(content)]
    return _THINK.sub("", content).strip(), "\n".join(t for t in thoughts if t)


def tool_text(r: ToolResult) -> str:
    text = r.text
    if r.image_png_b64:
        text = f"{text}\n{IMAGE_OMITTED}" if text else IMAGE_OMITTED
    text = text or "OK"
    return f"Error: {text}" if r.is_error and not text.startswith("Error") else text


_TYPES: dict[str, Any] = {"object": dict, "array": list, "string": str, "integer": int,
                          "number": (int, float), "boolean": bool}


def schema_errors(value: Any, schema: dict[str, Any], path: str = "arguments") -> list[str]:
    """Check `value` against the JSON Schema subset the tools use.

    Local servers don't constrain tool calls to their schemas the way strict tool use
    does, so calls are checked here and a mismatch goes back to the model as an error.
    """
    kind = schema.get("type")
    if kind in _TYPES and (not isinstance(value, _TYPES[kind])
                           or (isinstance(value, bool) and kind != "boolean")):
        return [f"{path} must be of type {kind}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path} must be one of {schema['enum']}"]
    errors = []
    if kind == "object":
        props = schema.get("properties", {})
        errors += [f"{path} is missing {k!r}" for k in schema.get("required", []) if k not in value]
        for k, v in value.items():
            if k in props:
                errors += schema_errors(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path} has unexpected property {k!r}")
    elif kind == "array" and "items" in schema:
        for i, v in enumerate(value):
            errors += schema_errors(v, schema["items"], f"{path}[{i}]")
    return errors


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw or not str(raw).strip():
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("arguments must be a JSON object")
    return data


class ChatAgent(Agent):
    def __init__(self, config: ChatConfig | None = None, client: Any = None):
        self.config = config or ChatConfig()
        base_url = self.config.base_url or os.environ.get("EGA_BASE_URL") or DEFAULT_BASE_URL
        self.model = resolve_model(self.config.model)
        if client is None:
            import openai

            api_key = self.config.api_key or os.environ.get("EGA_API_KEY") or "ollama"
            client = openai.OpenAI(base_url=base_url, api_key=api_key, max_retries=5)
        self.client = client
        self.messages: list[dict[str, Any]] = []
        # Calls with malformed arguments: never run, answered with this error instead.
        self._unparsed: dict[str, str] = {}
        self._ids = 0

    # epochs

    def begin_epoch(self, seed: EpochSeed) -> None:
        text = seed_text(seed)
        if seed.observation.image_png_b64:
            text = f"{text}\n\n{IMAGE_OMITTED}"
        self.messages = [{"role": "system", "content": self.system_prompt},
                         {"role": "user", "content": text}]
        self._unparsed = {}

    def _append_user(self, results: list[ToolResult], note: str | None) -> None:
        last = self.messages[-1]
        if last["role"] == "assistant" and last.get("tool_calls"):
            # Every tool call needs a tool message, in the order the model made them.
            by_id = {r.call_id: r for r in results}
            for tc in last["tool_calls"]:
                cid = tc["id"]
                content = self._unparsed.get(cid) or (tool_text(by_id[cid]) if cid in by_id
                                                       else "Error: not executed.")
                self.messages.append({"role": "tool", "tool_call_id": cid, "content": content})
            self._unparsed = {}
        if note:
            if self.messages[-1]["role"] == "user":
                # The last response was empty and never recorded: extend the pending user turn.
                self.messages[-1]["content"] += "\n\n" + note
            else:
                self.messages.append({"role": "user", "content": note})
        elif self.messages[-1]["role"] == "assistant":
            self.messages.append({"role": "user", "content": "Continue."})

    def _create(self, **extra: Any) -> Any:
        cfg = self.config
        kwargs: dict[str, Any] = dict(model=self.model, messages=self.messages, tools=self.tools,
                                      max_tokens=cfg.max_tokens, **extra)
        if cfg.temperature is not None:
            kwargs["temperature"] = cfg.temperature
        if cfg.reasoning_effort:
            kwargs["reasoning_effort"] = cfg.reasoning_effort
        return self.client.chat.completions.create(**kwargs)

    def _new_id(self) -> str:
        self._ids += 1
        return f"call_ega_{self._ids}"

    def _turn(self, resp: Any, record: bool) -> AgentTurn:
        choice = resp.choices[0]
        msg = choice.message
        content, inline_thinking = split_thinking(msg.content or "")
        reasoning = (getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None)
                     or inline_thinking)

        calls: list[ToolCall] = []
        history_calls: list[dict[str, Any]] = []
        schemas = {spec.name: spec.input_schema for spec in self.tool_specs}
        for tc in msg.tool_calls or []:
            cid, name = tc.id or self._new_id(), tc.function.name
            error = None
            try:
                args = _parse_arguments(tc.function.arguments)
            except ValueError as e:  # json.JSONDecodeError is a ValueError
                # Servers may re-parse arguments in the history, so keep valid JSON there.
                args = {}
                error = f"the arguments to {name} were not a valid JSON object ({e})"
            else:
                # Unknown tools are left to the environment, which reports them itself.
                problems = schema_errors(args, schemas[name]) if name in schemas else []
                if problems:
                    error = f"the arguments to {name} do not match its schema: " + "; ".join(problems[:5])
            if error is None:
                calls.append(ToolCall(cid, name, args))
            elif record:
                self._unparsed[cid] = f"Error: {error}. Not executed."
            history_calls.append({"id": cid, "type": "function", "function": {
                "name": name, "arguments": json.dumps(args)}})

        if record and (content or history_calls):
            # An empty assistant message is invalid in a later request, so it isn't kept.
            entry: dict[str, Any] = {"role": "assistant", "content": content or None}
            if reasoning:
                entry["reasoning"] = reasoning
            if history_calls:
                entry["tool_calls"] = history_calls
            self.messages.append(entry)

        stop = FINISH_REASONS.get(choice.finish_reason or "", choice.finish_reason or "")
        if getattr(msg, "refusal", None):
            stop = "refusal"
        elif history_calls and stop == "end_turn":
            stop = "tool_use"
        u = resp.usage
        prompt = getattr(u, "prompt_tokens", 0) or 0
        completion = getattr(u, "completion_tokens", 0) or 0
        texts = ([f"[thinking] {reasoning}"] if reasoning else []) + ([content] if content else [])
        return AgentTurn(text="\n".join(texts), calls=calls, stop_reason=stop,
                         input_tokens=prompt, output_tokens=completion,
                         context_tokens=prompt + completion)

    def act(self, results: list[ToolResult], note: str | None = None) -> AgentTurn:
        self._append_user(results, note)
        return self._turn(self._create(), record=True)

    def summarize(self, results: list[ToolResult]) -> AgentTurn:
        self._append_user(results, SUMMARY_REQUEST)
        # Tools stay declared (the conversation prefix is unchanged) but can't be called.
        resp = self._create(tool_choice="none")
        turn = self._turn(resp, record=False)
        # Only the visible text counts as the summary; any tool call here is ignored.
        content = split_thinking(resp.choices[0].message.content or "")[0]
        turn.text = "" if turn.stop_reason == "refusal" else content
        turn.calls = []
        return turn
