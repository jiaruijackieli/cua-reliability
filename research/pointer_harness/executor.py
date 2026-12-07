"""Pointer's single executor (upstream agent_executor.py) on an open model behind an OpenAI-compatible endpoint.

Same tools, system prompt, inner loop and plan tools as upstream; what changes is the model interface:
- Tools are rendered into the system prompt as functions and called in the Qwen XML format
  (<tool_call><function=NAME><parameter=P>...</parameter></function></tool_call>), parsed here
  (the vLLM server runs without a tool parser). Parameters are typed by each tool's JSON schema.
- GUI coordinates use the 0-999 relative grid the open model was trained on (upstream: 1280x720 for Claude).
- Tool results go back as <tool_response> blocks in a user turn; the next step's screenshot and task/plan
  prompt join the same turn. Thinking is kept only for the replies since the last screenshot (as Qwen's
  chat template does for tool chains); older replies keep their visible text and calls.
- The 5 most recent images are kept (upstream executor_n_recent_images=5). Tool text is capped at
  TOOL_TEXT_CHARS. Context compaction (upstream: Claude Haiku 4.5 summary at 0.8 x 256k tokens) summarizes
  the older history with the executor's own endpoint once a prompt passes COMPACT_AT of the context window.

One run() call is one harness step: LLM turns and non-GUI tool calls repeat (up to inner_budget turns) until
a GUI tool returns pyautogui code, `done` / `fail` returns an ExecutorAction, or the budget runs out (None).
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter
from typing import Any, Optional, Union

from pointer import tools as ptools
from pointer.prompts import CONSOLIDATED_EXECUTOR_SYSTEM_PROMPT
from pointer.types import AgentState, ExecutorAction, ExecutorDecision
from pointer.utils import ToolResult

from .gui import gui_code, scaler
from .plan_view import PLAN_VIEWS, render, restrict, view_note
from .vm import run_tool

logger = logging.getLogger("desktopenv.agent")

# Upstream EXECUTOR_TOOLS, same order
EXECUTOR_TOOLS = [ptools.RUN_PYTHON, ptools.RUN_BASH, ptools.READ_FILE, ptools.WRITE_FILE, ptools.INSTALL_PACKAGE,
                  ptools.RUN_BACKGROUND, ptools.CHROME_CDP, ptools.CLICK, ptools.TYPE, ptools.SCROLL,
                  ptools.DRAG_AND_DROP, ptools.HOTKEY, ptools.HOLD_AND_PRESS, ptools.WAIT, ptools.OPEN,
                  ptools.SWITCH_APPLICATIONS, ptools.CLOSE_APPLICATION, ptools.LIST_WINDOWS, ptools.SCREENSHOT,
                  ptools.MARK_MILESTONE_DONE, ptools.UPDATE_MILESTONE, ptools.ADD_MILESTONE, ptools.DELETE_MILESTONE,
                  ptools.SET_SUB_MILESTONES, ptools.MARK_SUB_MILESTONE_DONE, ptools.TASK_DONE, ptools.TASK_FAIL]
PLAN_TOOLS = ("mark_milestone_done", "update_milestone", "add_milestone", "delete_milestone",
              "set_sub_milestones", "mark_sub_milestone_done")

SPACE = (999, 999)
SPACE_TEXT = "0-999 relative space"
# Coordinate wording in the tool descriptions and system prompt; each edit asserts its text is present
SCHEMA_EDITS = (("in 1280x720 space", f"in {SPACE_TEXT}"), ("in a 1280x720 space", f"in a {SPACE_TEXT}"))
PROMPT_EDITS = (
    ("- Screen coordinates are in a 1280x720 coordinate space.",
     "- Screen coordinates are in a 0-999 relative coordinate space: [0, 0] is the top-left corner of the "
     "screenshot and [999, 999] the bottom-right corner, whatever the image size."),
)

GUI_RESULT_TEXT = "GUI action submitted. The result will be visible in the next screenshot."
NO_TOOL_TEXT = "Please use your tools to proceed."  # upstream LLMClient.generate_and_process
NOT_EXECUTED_TEXT = "Not executed: a prior tool returned control to the harness."
TOOL_TEXT_CHARS = 20_000
COMPACT_AT = 0.75
REMOVED_IMAGE_TEXT = "[older image removed]"


def tool_functions() -> list[dict]:
    """Upstream's executor tool schemas as chat-template functions, with the coordinate space edited."""
    functions = []
    text = json.dumps([t.schema for t in EXECUTOR_TOOLS])
    for old, new in SCHEMA_EDITS:
        assert old in text, f"tool schema edit not found: {old!r}"
        text = text.replace(old, new)
    for schema in json.loads(text):
        functions.append({"type": "function", "function": {
            "name": schema["name"], "description": schema["description"], "parameters": schema["input_schema"]}})
    return functions


def system_prompt(functions: list[dict], prompt: Optional[str] = None) -> str:
    """The executor prompt (default: upstream's with the coordinate edits) followed by the tool block."""
    if prompt is None:
        prompt = CONSOLIDATED_EXECUTOR_SYSTEM_PROMPT
        for old, new in PROMPT_EDITS:
            assert old in prompt, f"executor prompt edit not found: {old[:60]!r}"
            prompt = prompt.replace(old, new)
    tools = "\n".join(json.dumps(f) for f in functions)
    return (
        prompt + "\n\n"
        "# Tools\n\n"
        "You have access to the following functions:\n\n"
        f"<tools>\n{tools}\n</tools>\n\n"
        "If you choose to call a function ONLY reply in the following format with NO suffix:\n\n"
        "<tool_call>\n<function=example_function_name>\n<parameter=example_parameter_1>\nvalue_1\n</parameter>\n"
        "<parameter=example_parameter_2>\nThis is the value for the second parameter\nthat can span\n"
        "multiple lines\n</parameter>\n</function>\n</tool_call>\n\n"
        "<IMPORTANT>\nReminder:\n"
        "- Function calls MUST follow the specified format: an inner <function=...></function> block must be "
        "nested within <tool_call></tool_call> XML tags\n"
        "- Required parameters MUST be specified\n"
        "- You may call several functions in one reply, one <tool_call> block each; they run in order, and a "
        "GUI action or done/fail ends the reply's calls\n"
        "- You may provide optional reasoning for your function call in natural language BEFORE the function "
        "call, but NOT after\n"
        "- Arrays and booleans are JSON values, e.g. [500, 300] and true\n"
        "</IMPORTANT>")


def _convert(value: str, schema: dict):
    kind = schema.get("type")
    if kind == "string" or kind is None:
        return value
    stripped = value.strip()
    if kind == "integer":
        return int(float(stripped))
    if kind == "number":
        return float(stripped)
    if kind == "boolean":
        return stripped.lower() in ("true", "1", "yes")
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        if kind != "array":
            raise
        # Unquoted lists such as "500, 300" or "['ctrl', 'c']"
        items = [p.strip(" '\"") for p in stripped.strip("[]").split(",") if p.strip(" '\"")]
        return [int(float(p)) for p in items] if schema.get("items", {}).get("type") == "integer" else items


def parse_tool_calls(response: str, functions: list[dict]) -> list[dict]:
    """Function calls in a reply (after its thinking), in order, as {"name", "input", "error"}.

    A <function=...> block counts with or without its <tool_call> wrapper. A value sits between one wrapper
    newline on each side; only those are removed, so typed text keeps its own leading/trailing whitespace.
    """
    body = response.rpartition("</think>")[2]
    schemas = {f["function"]["name"]: f["function"]["parameters"].get("properties", {}) for f in functions}
    calls = []
    for match in re.finditer(r"<function=([^>\s]+)\s*>(.*?)</function>", body, re.DOTALL):
        name, inner = match.group(1).strip(), match.group(2)
        call: dict[str, Any] = {"name": name, "input": {}, "error": None}
        for param in re.finditer(r"<parameter=([^>\s]+)\s*>(.*?)</parameter>", inner, re.DOTALL):
            key, value = param.group(1).strip(), param.group(2)
            value = value[1:] if value.startswith("\n") else value
            value = value[:-1] if value.endswith("\n") else value
            try:
                call["input"][key] = _convert(value, schemas.get(name, {}).get(key, {}))
            except (ValueError, json.JSONDecodeError):
                call["error"] = f"Parameter {key!r} is not a valid {schemas[name][key].get('type')}: {value[:200]!r}"
        calls.append(call)
    return calls


def strip_thinking(response: str) -> str:
    return response.rpartition("</think>")[2].strip()


def _text_of(result: ToolResult) -> str:
    if result.error:
        text = f"Error: {result.error}" + (f"\nOutput:\n{result.output}" if result.output else "")
    else:
        text = result.output or "Action completed successfully"
    if len(text) > TOOL_TEXT_CHARS:
        text = text[:TOOL_TEXT_CHARS] + f"\n... [truncated — {len(text)} chars, showing first {TOOL_TEXT_CHARS}]"
    return text


def _image(b64: str) -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}


class OpenExecutor:
    def __init__(self, model: str, base_url: str, max_tokens: int = 16384, temperature: float = 0.6,
                 top_p: float = 0.95, images_to_keep: int = 5, inner_budget: int = 20,
                 context_tokens: int = 131072, request_timeout: float = 1800, screen=(1920, 1080),
                 plan_view: str = "full"):
        if plan_view not in PLAN_VIEWS:
            raise ValueError(f"plan_view must be one of {PLAN_VIEWS}, got {plan_view!r}")
        self.plan_view = plan_view  # full: upstream (whole plan); current: the current milestone only
        self.model, self.base_url = model, base_url
        self.max_tokens, self.temperature, self.top_p = max_tokens, temperature, top_p
        self.images_to_keep, self.inner_budget = images_to_keep, inner_budget
        self.context_tokens, self.request_timeout = context_tokens, request_timeout
        self.scale = scaler(SPACE, screen)
        self.functions = tool_functions()
        self.system = system_prompt(self.functions) + view_note(plan_view)
        self.reset()

    def reset(self):
        self.env = None
        self.history: list[dict] = []  # user / assistant turns; user content is a list of blocks
        self.pending: list[dict] = []  # tool responses waiting for the next user turn
        self.stats: list[dict] = []  # per LLM call (status.json "inference")
        self.tool_counts: Counter = Counter()
        self.unknown_tools: list[str] = []
        self.compactions: list[dict] = []
        self.last_prompt_tokens = 0
        self.last_response = ""

    # -- messages ------------------------------------------------------------------

    def _user_turn(self, blocks: list[dict], step_start: bool = False):
        content = self.pending + blocks
        self.pending = []
        self.history.append({"role": "user", "content": content, "step_start": step_start})

    def _respond(self, text: str, b64: Optional[str] = None):
        self.pending.append({"type": "text", "text": f"<tool_response>\n{text}"})
        if b64:
            self.pending.append(_image(b64))
        self.pending.append({"type": "text", "text": "\n</tool_response>\n"})

    def build_messages(self) -> list[dict]:
        """System + history, with thinking dropped before the last step start and only the newest images."""
        last_step = max((i for i, m in enumerate(self.history) if m.get("step_start")), default=0)
        messages = []
        for i, m in enumerate(self.history):
            if m["role"] == "assistant":
                text = m["content"] if i > last_step else strip_thinking(m["content"])
                messages.append({"role": "assistant", "content": text})
            else:
                messages.append({"role": "user", "content": [dict(b) for b in m["content"]]})
        images = [b for m in messages if m["role"] == "user" for b in m["content"] if b["type"] == "image_url"]
        for block in images[:max(0, len(images) - self.images_to_keep)]:
            block.clear()
            block.update({"type": "text", "text": REMOVED_IMAGE_TEXT})
        return [{"role": "system", "content": self.system}] + messages

    # -- LLM -------------------------------------------------------------------------

    def _client(self):
        from openai import OpenAI
        return OpenAI(base_url=self.base_url, api_key="EMPTY", timeout=self.request_timeout, max_retries=2)

    def call_llm(self) -> str:
        if self.last_prompt_tokens > COMPACT_AT * self.context_tokens:
            self.compact()
        start = time.monotonic()
        try:
            response = self._create(self.build_messages(), self.max_tokens, thinking=True)
        except Exception as e:  # the prompt outgrew the window before the size check caught it
            if "maximum context length" not in str(e) and "too long" not in str(e).lower():
                raise
            self.compact()
            response = self._create(self.build_messages(), self.max_tokens, thinking=True)
        content = response.choices[0].message.content or ""
        if not content.strip():
            raise RuntimeError("Endpoint returned no content")
        self.last_prompt_tokens = response.usage.prompt_tokens if response.usage else 0
        self.stats.append({"seconds": time.monotonic() - start, "finish_reason": response.choices[0].finish_reason,
                           "usage": response.usage.model_dump() if response.usage else None})
        return content

    def _create(self, messages, max_tokens, thinking):
        return self._client().chat.completions.create(
            model=self.model, messages=messages, max_tokens=max_tokens, temperature=self.temperature,
            top_p=self.top_p, extra_body={"chat_template_kwargs": {"enable_thinking": thinking}})

    def compact(self):
        """Upstream LLMContextManager.compact: summarize the older ~80% of the history, keep the rest."""
        n = len(self.history)
        cut = next((i for i in range(n - max(4, n // 5), 0, -1) if self.history[i]["role"] == "user"), None)
        if cut is None:
            return
        cold, tail = self.history[:cut], self.history[cut:]
        lines = []
        for m in cold:
            if m["role"] == "assistant":
                lines.append(f"ASSISTANT: {strip_thinking(m['content'])[:1000]}")
            else:
                lines.append("USER: " + " ".join(b["text"][:1000] for b in m["content"] if b["type"] == "text"))
        history_text = "\n".join(lines)[-100_000:]
        # Upstream summarize_history prompt
        prompt = ("You are given a log of an AI agent's task execution history on an Ubuntu VM. "
                  "Produce a structured summary with two sections:\n\n"
                  "## Task\nOne sentence describing the original task.\n\n"
                  "## Actions\nList each tool call and its result in this exact format:\n"
                  "- tool_name: <max 50 char summary of result>\n\n"
                  "Rules:\n- Each result summary MUST be 50 characters or fewer\n"
                  "- Include ALL tool calls from the history\n- If a tool errored, prefix with ERROR:\n"
                  "- End with a ## State section (one sentence on current progress)\n\n"
                  f"<HISTORY>\n{history_text}\n</HISTORY>")
        start = time.monotonic()
        try:
            reply = self._create([{"role": "system", "content": "You are a concise summarizer of AI agent task logs."},
                                  {"role": "user", "content": prompt}], 2048, thinking=False)
            summary = strip_thinking(reply.choices[0].message.content or "") or "[Summary unavailable]"
        except Exception as e:
            summary = f"[Summary failed: {e}]"
        block = {"type": "text", "text": f"<CONTEXT_SUMMARY>\n{summary}\n</CONTEXT_SUMMARY>\n"}
        tail[0] = {**tail[0], "content": [block] + tail[0]["content"]}
        self.history = tail
        self.last_prompt_tokens = 0
        self.compactions.append({"messages_before": n, "messages_after": len(tail),
                                 "seconds": time.monotonic() - start, "summary_chars": len(summary)})
        logger.info(f"Executor context compacted: {n} -> {len(tail)} messages\n{summary}")

    # -- tools -------------------------------------------------------------------------

    def _dispatch(self, call: dict, state: AgentState) -> tuple[Union[ExecutorAction, str, None], ToolResult]:
        name, inp = call["name"], call["input"]
        if call["error"]:
            return None, ToolResult(error=call["error"])
        code = gui_code(name, inp, self.scale)
        if code is not None:
            return code, ToolResult(output=GUI_RESULT_TEXT)
        if name == "done":
            return ExecutorAction(ExecutorDecision.DONE, inp.get("summary", "")), ToolResult(output="Task complete.")
        if name == "fail":
            return ExecutorAction(ExecutorDecision.FAIL, inp.get("reason", "")), ToolResult(output="Task failed.")
        if name in PLAN_TOOLS:
            return None, plan_tool(state.plan, name, inp, self.plan_view)
        result = run_tool(self.env, name, inp, image_size=(1280, 720), native_pdf=False)
        if result.error and result.error.startswith("Unknown tool:"):
            self.unknown_tools.append(name)
        return None, result

    def step_blocks(self, instruction: str, state: AgentState, screenshot_b64: str) -> list[dict]:
        """The user-turn content that starts a step: the screenshot, task and plan."""
        parts = [f"Task: {instruction}", f"\nPlan:\n{render(state.plan, self.plan_view)}",
                 "Decide what action to take next using your available tools."]
        blocks = []
        if screenshot_b64:
            blocks.append(_image(screenshot_b64))
            parts.append("The current screenshot is attached.")
        blocks.append({"type": "text", "text": "\n".join(parts)})
        return blocks

    def run(self, instruction: str, state: AgentState, screenshot_b64: str):
        """Upstream Executor.run: (ExecutorAction | pyautogui code | None, state)."""
        self._user_turn(self.step_blocks(instruction, state, screenshot_b64), step_start=True)
        for _ in range(self.inner_budget):
            response = self.call_llm()
            self.last_response = response
            self.history.append({"role": "assistant", "content": response})
            calls = parse_tool_calls(response, self.functions)
            self.stats[-1]["tools"] = [c["name"] for c in calls]
            if not calls:
                self._user_turn([{"type": "text", "text": NO_TOOL_TEXT}])
                continue
            action = None
            for call in calls:
                if action is not None:
                    self._respond(NOT_EXECUTED_TEXT)
                    continue
                self.tool_counts[call["name"]] += 1
                action, result = self._dispatch(call, state)
                logger.info(f"Executor tool {call['name']} {json.dumps(call['input'])[:500]} -> "
                            f"{_text_of(result)[:500]}")
                self._respond(_text_of(result), result.base64_data if (result.media_type or "").startswith(
                    "image/") else None)
            if action is not None:
                return action, state
            self._user_turn([])
        return None, state


def plan_tool(plan, name: str, inp: dict, view: str = "full") -> ToolResult:
    """Upstream's milestone tool handlers; `view` is what the executor sees of the plan (plan_view.py)."""
    if plan is None:
        return ToolResult(error="No plan exists.")
    inp, refused = restrict(plan, name, inp, view)
    if refused:
        return ToolResult(error=refused)
    if name == "mark_milestone_done":
        done = plan.mark_current_completed()
        return ToolResult(output=f"Milestone completed: {done.description}\n\n{render(plan, view)}")
    if name == "update_milestone":
        if inp.get("milestone_idx") is None:
            return ToolResult(error="milestone_idx is required.")
        if not str(inp.get("new_description", "")).strip():
            return ToolResult(error="new_description cannot be empty.")
        error = plan.update_milestone(inp["milestone_idx"], inp["new_description"])
        return ToolResult(error=error) if error else ToolResult(
            output=f"Milestone {inp['milestone_idx']} updated.\n\n{render(plan, view)}")
    if name == "add_milestone":
        description = str(inp.get("description", ""))
        if not description.strip():
            return ToolResult(error="description cannot be empty.")
        error = plan.add_milestone(description, inp.get("idx"))
        position = inp.get("idx") if inp.get("idx") is not None else len(plan.milestones)
        return ToolResult(error=error) if error else ToolResult(
            output=f"Milestone added at position {position}.\n\n{render(plan, view)}")
    if name == "delete_milestone":
        if inp.get("milestone_idx") is None:
            return ToolResult(error="milestone_idx is required.")
        error = plan.delete_milestone(inp["milestone_idx"])
        return ToolResult(error=error) if error else ToolResult(
            output=f"Milestone {inp['milestone_idx']} deleted.\n\n{render(plan, view)}")
    if name == "set_sub_milestones":
        if not inp.get("sub_milestones"):
            return ToolResult(error="sub_milestones list cannot be empty.")
        error = plan.set_sub_milestones(inp["sub_milestones"])
        return ToolResult(error=error) if error else ToolResult(
            output=f"Sub-milestones set for current milestone.\n\n{render(plan, view)}")
    if inp.get("sub_milestone_idx") is None:
        return ToolResult(error="sub_milestone_idx is required.")
    error = plan.mark_sub_milestone_done(inp["sub_milestone_idx"])
    return ToolResult(error=error) if error else ToolResult(
        output=f"Sub-milestone {inp['sub_milestone_idx']} marked done.\n\n{render(plan, view)}")
