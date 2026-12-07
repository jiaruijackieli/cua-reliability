"""Single-turn model calls returning structured output: Claude through one forced-by-instruction tool, and an open
model on vLLM (the operator's GPU executor) through one JSON object after its thinking.

Every role in the casefile arm is stateless across calls: what a call needs (task, evidence, work order, ledger,
recent actions, current page) is rebuilt into one user message each time, so nothing important lives only in a
long conversation. The static prefix (system + task block) carries cache_control so repeated calls hit the cache.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re
import time
from typing import Optional

from PIL import Image

from pointer_harness.claude_agents import make_bedrock_client

logger = logging.getLogger("hab_casefile")

OPUS = "global.anthropic.claude-opus-5-5"
SONNET = "global.anthropic.claude-sonnet-5-5"
PRICES = {"input_tokens": 4.0, "output_tokens": 20.0, "cache_read_input_tokens": 0.20,
          "cache_creation_input_tokens": 5.0}  # $ per M tokens, Opus 5.5
MODEL_PRICES = {OPUS: PRICES,
                SONNET: {"input_tokens": 2.0, "output_tokens": 10.0, "cache_read_input_tokens": 0.10,
                         "cache_creation_input_tokens": 2.5}}


def prices_for(model: str) -> dict:
    return MODEL_PRICES.get(model) or (MODEL_PRICES[SONNET] if "sonnet" in str(model) else PRICES)


def png_block(png: bytes, size=(1280, 720)) -> dict:
    img = Image.open(io.BytesIO(png))
    if img.size != size:
        img = img.resize(size)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.b64encode(buf.getvalue()).decode()}}


def text_block(text: str, cache: bool = False) -> dict:
    block = {"type": "text", "text": text}
    if cache:
        block["cache_control"] = {"type": "ephemeral"}
    return block


class Claude:
    def __init__(self, model: str = OPUS, client=None):
        self.model, self.client = model, client
        self.calls: list[dict] = []

    def respond(self, role: str, system: str, blocks: list[dict], tool_name: str, tool_description: str,
                schema: dict, effort: str = "high", max_tokens: int = 32000, retries: int = 2,
                tools: Optional[list[dict]] = None, on_stream_start=None) -> dict:
        """One call; the answer is the input of the `tool_name` tool call. Re-asks once if the tool isn't used.
        `tools` replaces the single tool built from tool_name/schema: calls that share a cached prefix must send a
        byte-identical tool list (tools render before system and messages). `on_stream_start` is called once, when
        the first response starts streaming, which is when its cache entry becomes readable by other requests."""
        if self.client is None:
            self.client = make_bedrock_client()
        if tools is None:
            tools = [{"name": tool_name, "description": tool_description, "input_schema": schema}]
        messages = [{"role": "user", "content": blocks}]
        for attempt in range(retries + 1):
            start = time.monotonic()
            response = self._create(role, system, tools, messages, effort, max_tokens, on_stream_start)
            on_stream_start = None
            usage = response.usage.model_dump()
            call = {"role": role, "model": self.model, "seconds": time.monotonic() - start,
                    "stop_reason": response.stop_reason,
                    "usage": {k: v for k, v in usage.items() if isinstance(v, (int, float))}, "effort": effort}
            self.calls.append(call)
            for block in response.content:
                if getattr(block, "type", None) == "tool_use" and block.name == tool_name:
                    return dict(block.input or {})
            text = " ".join(getattr(b, "text", "") or "" for b in response.content if getattr(b, "type", "") == "text")
            logger.warning(f"[{role}] no {tool_name} call (stop={response.stop_reason}): {text[:300]}")
            params = [{k: v for k, v in b.model_dump().items() if v is not None} for b in response.content]
            messages = [messages[0], {"role": "assistant", "content": params},
                        {"role": "user", "content": [text_block(f"Answer by calling the {tool_name} tool.")]}]
        raise RuntimeError(f"[{role}] the model never called {tool_name}")

    def _create(self, role, system, tools, messages, effort, max_tokens, on_stream_start=None):
        last = None
        for attempt in range(6):
            try:
                with self.client.messages.stream(
                        model=self.model, max_tokens=max_tokens,
                        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                        tools=tools, messages=messages, output_config={"effort": effort}) as stream:
                    if on_stream_start is not None:
                        next(stream, None)  # first event: the prompt is prefilled and its cache entry readable
                        on_stream_start()
                        on_stream_start = None
                    return stream.get_final_message()
            except Exception as e:  # throttling / transient; the SDK retried already
                if on_stream_start is not None and attempt == 5:
                    on_stream_start()  # never leave waiters blocked
                last = e
                logger.warning(f"[{role}] Claude call failed ({attempt + 1}/6): {e}")
                time.sleep(min(60, 2 ** (attempt + 2)))
        raise RuntimeError(f"[{role}] all Claude attempts failed: {last}")

    def totals(self) -> dict:
        out: dict = {"calls": len(self.calls), "seconds": 0.0, "usd": 0.0, "by_role": {}}
        for c in self.calls:
            out["seconds"] += c["seconds"]
            r = out["by_role"].setdefault(c["role"], {"calls": 0, "seconds": 0.0, "usd": 0.0})
            r["calls"] += 1
            r["seconds"] += c["seconds"]
            usd = sum(c["usage"].get(k, 0) * p / 1e6 for k, p in prices_for(c.get("model", self.model)).items())
            r["usd"] += usd
            out["usd"] += usd
            for k, v in c["usage"].items():
                out[k] = out.get(k, 0) + v
        return out


def dumps(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False, default=str)


# open-model executor (vLLM)

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def to_openai(blocks: list[dict]) -> list[dict]:
    """Anthropic content blocks -> OpenAI chat content (text / base64 image_url); cache markers are dropped."""
    out = []
    for b in blocks:
        if b.get("type") == "text":
            out.append({"type": "text", "text": b["text"]})
        elif b.get("type") == "image":
            src = b["source"]
            out.append({"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
    return out


def json_objects(text: str) -> list[dict]:
    """Every top-level JSON object in `text`, in order: raw_decode from each '{' that is not inside an object
    already decoded, so trailing text after an object (a stray '}', a second object, prose, the closing fence)
    never invalidates it. Braces inside strings are handled by the decoder."""
    dec, out = json.JSONDecoder(), []
    i = text.find("{")
    while i >= 0:
        try:
            obj, end = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict):
            out.append(obj)
        i = text.find("{", end)
    return out


def parse_json_answer(text: str, schema: dict, deep: bool = False) -> dict:
    """The answer object after </think>: the last top-level JSON object that has the schema's required keys
    (11-21: the 27B often wrote a valid object followed by more text, which json.loads rejected as "Extra data").
    Raises ValueError with a message the model can act on if it is missing, invalid, or lacks a required key."""
    text = text.rpartition("</think>")[2]
    required = schema.get("required", [])
    complete = [o for o in json_objects(text) if all(k in o for k in required)]
    if complete:
        return _check_answer(complete[-1], schema, deep)
    # no usable object: diagnose the last fenced / balanced candidate, as before
    candidates = JSON_FENCE_RE.findall(text)
    end = text.rfind("}")
    if not candidates and end >= 0:  # no fence: the last balanced {...} (braces inside strings are rare here)
        depth = 0
        for i in range(end, -1, -1):
            depth += {"}": 1, "{": -1}.get(text[i], 0)
            if depth == 0:
                candidates = [text[i:end + 1]]
                break
    if not candidates:
        raise ValueError("no JSON object found in your reply")
    try:
        obj = json.JSONDecoder().raw_decode(candidates[-1].strip())[0]
    except json.JSONDecodeError as e:
        raise ValueError(f"the JSON object is not valid JSON ({e})")
    return _check_answer(obj, schema, deep)


def _check_answer(obj, schema: dict, deep: bool) -> dict:
    if not isinstance(obj, dict):
        raise ValueError("the answer must be a JSON object")
    missing = [k for k in schema.get("required", []) if k not in obj]
    if missing:
        raise ValueError(f"the JSON object lacks required keys: {', '.join(missing)}")
    for key, spec in schema.get("properties", {}).items():
        want = {"array": list, "object": dict, "string": str, "boolean": bool}.get(spec.get("type"))
        if key in obj and want and not isinstance(obj[key], want):
            raise ValueError(f"{key!r} must be a JSON {spec['type']}")
        if deep and key in obj:
            _check_shape(obj[key], spec, key)
    return obj


def _check_shape(value, spec: dict, path: str) -> None:
    """Nested containers must have the schema's shape (lists of objects really are objects, with their required
    keys), so code that walks a work order never meets a bare string where it expects a deliverable. Scalars are
    not type-checked below the top level (a number where a string is asked is harmless)."""
    if spec.get("type") == "array" and isinstance(value, list) and spec.get("items", {}).get("type") == "object":
        for i, item in enumerate(value):
            _check_shape(item, spec["items"], f"{path}[{i}]")
    elif spec.get("type") == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{path!r} must be a JSON object")
        missing = [k for k in spec.get("required", []) if k not in value]
        if missing:
            raise ValueError(f"{path!r} lacks required keys: {', '.join(missing)}")
        for key, sub in spec.get("properties", {}).items():
            if key in value:
                if sub.get("type") in ("array", "object") and not isinstance(
                        value[key], list if sub["type"] == "array" else dict):
                    raise ValueError(f"{path}.{key} must be a JSON {sub['type']}")
                _check_shape(value[key], sub, f"{path}.{key}")


PLANNER_ROLES = ("decide", "reconcile", "review")  # their work orders get the nested shape check


class OpenModel:
    """Same respond() contract as Claude, for an open model behind vLLM's OpenAI-compatible endpoint (the GPU
    executor, e.g. Qwen3.8-27B). The answer is one JSON object matching the role's schema, written after the
    model's thinking; sampling and thinking follow the Pointer executor (pointer_harness/executor.py). `effort` has
    no meaning here and is only recorded. GPU time is costed per run (host $/h), so usd is 0."""

    def __init__(self, model: str, base_url: str, max_tokens: int = 16384, temperature: float = 0.6,
                 top_p: float = 0.95, request_timeout: float = 1800, context: int = 131072):
        self.model, self.base_url = model, base_url
        self.max_tokens, self.temperature, self.top_p = max_tokens, temperature, top_p
        self.context = context  # vLLM --max-model-len; the output budget shrinks so prompt + output fit
        self.request_timeout = request_timeout
        self.client = None
        self.calls: list[dict] = []

    def respond(self, role: str, system: str, blocks: list[dict], tool_name: str, tool_description: str,
                schema: dict, effort: str = "high", max_tokens: Optional[int] = None, retries: int = 2,
                tools: Optional[list[dict]] = None, on_stream_start=None) -> dict:
        """`tools` (the shared planner layout) moves the OUTPUT instruction from the system prompt to the end of
        the user message, so calls with different answer schemas keep a byte-identical prefix (system + TASK +
        EVIDENCE) for vLLM's prefix cache. `on_stream_start` is called at once: the open model is costed per GPU
        hour, so drafts never wait for each other."""
        if on_stream_start is not None:
            on_stream_start()
        if self.client is None:
            from openai import OpenAI
            self.client = OpenAI(base_url=self.base_url, api_key="EMPTY", timeout=self.request_timeout,
                                 max_retries=2)
        output = (f"OUTPUT ({tool_name}: {tool_description}): after thinking, reply with exactly one JSON "
                  f"object in a ```json fenced block, matching this JSON schema:\n{json.dumps(schema)}")
        content = to_openai(blocks)
        if tools is None:
            system = f"{system}\n\n{output}"
        else:
            content = content + [{"type": "text", "text": output}]
        messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        error = None
        for attempt in range(retries + 1):
            start = time.monotonic()
            response = self._create(role, messages, self.output_budget(messages, max_tokens))
            choice = response.choices[0]
            content = choice.message.content or ""
            usage = response.usage.model_dump() if response.usage else {}
            self.calls.append({"role": role, "seconds": time.monotonic() - start, "stop_reason": choice.finish_reason,
                               "usage": {k: v for k, v in usage.items() if isinstance(v, (int, float))},
                               "effort": effort, "model": self.model})
            try:
                return parse_json_answer(content, schema, deep=role in PLANNER_ROLES)
            except ValueError as e:
                error = e
                answer = content.rpartition("</think>")[2].strip()
                self.calls[-1]["parse_error"] = str(e)
                self.calls[-1]["bad_answer_tail"] = answer[-2000:]  # kept for diagnosis (raw text was not, before 11-21)
                logger.warning(f"[{role}] {self.model} answer unusable (finish={choice.finish_reason}): {e}")
                cut = (" Your reply was cut off at the output limit before the JSON was complete: think more "
                       "briefly and write the JSON object sooner." if choice.finish_reason == "length" else "")
                messages = messages[:2] + [{"role": "assistant", "content": answer[-4000:] or "(empty)"},
                                           {"role": "user", "content": [{"type": "text", "text": (
                                               f"Your reply could not be used: {e}.{cut} Reply again with exactly "
                                               "one JSON object in a ```json fenced block, matching the schema.")}]}]
        raise RuntimeError(f"[{role}] {self.model} never returned a usable {tool_name} object: {error}")

    def output_budget(self, messages: list[dict], wanted: Optional[int]) -> int:
        """min(wanted, cap), shrunk so that a conservative prompt estimate (3 chars/token, images ~1.5k) plus the
        output fits the context; never below 4096 (vLLM then rejects an over-long prompt, which is reported)."""
        chars, images = 0, 0
        for m in messages:
            parts = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
            for part in parts:
                if part.get("type") == "text":
                    chars += len(part["text"])
                else:
                    images += 1
        room = self.context - chars // 3 - 1500 * images - 1024
        return max(4096, min(wanted or self.max_tokens, self.max_tokens, room))

    def _create(self, role, messages, max_tokens):
        last = None
        for attempt in range(4):
            try:
                return self.client.chat.completions.create(
                    model=self.model, messages=messages, max_tokens=max_tokens, temperature=self.temperature,
                    top_p=self.top_p, extra_body={"chat_template_kwargs": {"enable_thinking": True}})
            except Exception as e:
                last = e
                logger.warning(f"[{role}] {self.model} call failed ({attempt + 1}/4): {e}")
                time.sleep(min(60, 2 ** (attempt + 2)))
        raise RuntimeError(f"[{role}] all {self.model} attempts failed: {last}")

    def totals(self) -> dict:
        out: dict = {"calls": len(self.calls), "seconds": 0.0, "usd": 0.0, "parse_errors": 0, "by_role": {}}
        for c in self.calls:
            out["seconds"] += c["seconds"]
            out["parse_errors"] += "parse_error" in c
            r = out["by_role"].setdefault(c["role"], {"calls": 0, "seconds": 0.0, "usd": 0.0})
            r["calls"] += 1
            r["seconds"] += c["seconds"]
            for k, v in c["usage"].items():
                out[k] = out.get(k, 0) + v
        return out
