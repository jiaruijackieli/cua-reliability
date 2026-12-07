"""The GUI observer of the `observer` arm (observer_agent.py): a small GUI-trained vision model (UI-Mate-9B by
default, OpenAI-compatible endpoint) that is the executor's only access to the screen. The executor (the thinker,
Qwen3.8-27B) never sees a screenshot; everything it knows about the page is text this module returns.

Three operations, each on the current screenshot:
- describe  a structured transcript of the visible page (page, alerts, content verbatim, controls with their
            current values, scroll state) and, given the previous screenshot and the last action, what changed.
            Task-agnostic: the observer is not told the task, so its reports are observations, not judgements.
- ask       a free-form question answered from the screen only (exact values, presence checks, verification).
- locate    grounding: an element description from the thinker -> a 0-999 coordinate, in UI-Mate's own trained
            format (its computer_use system prompt and tool call), or "not found".

Every call is recorded in `calls` (kind, seconds, tokens, input and output text) for the report.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Optional

from agents.ui_mate_agent import build_system_prompt, extract_action_text, extract_xml_tool_calls

DESCRIBE_SYSTEM = """You are the eyes of a computer-use agent that cannot see the screen. You get screenshots of a
web browser tab (1280x720) showing healthcare administration portals (an EHR, payer portals, a fax portal). Report
exactly what is visible. Never guess, infer or summarize away detail: the agent acts only on what you write.

Rules:
- Copy text VERBATIM, character for character: names, IDs, member numbers, codes (ICD-10, CPT, HCPCS), dates,
  amounts, phone/fax numbers, status words. If a value is too small or blurred to read, write [unreadable].
- Keep each label with its value ("Member ID: XK-48213"). Tables: one line per row, "Column: value | Column: value".
- List every interactive element you can see with its kind and visible label, plus its current state:
  [button] "Submit", [link] "Documents", [tab] "Clinical Notes" (selected), [field] "Diagnosis code" = "M17.11",
  [field] "Notes" = (empty), [dropdown] "Status" = "Pending", [checkbox] "Urgent" (checked), [radio] "Yes" (selected).
- Fields: write the value shown in the field, or (empty); write the placeholder only as (placeholder "...").
- Mention dialogs, modals, popups, toasts, banners, validation errors and confirmation numbers first and verbatim.
- Say whether the page continues above or below the visible area (scrollbar, cut-off content).
- Describe only what is visible now. Do not suggest actions."""

DESCRIBE_FORMAT = """Answer in exactly this format:
PAGE: <portal and page, e.g. "EHR - patient chart, Prior Auth tab"; include the visible page heading>
{change}ALERTS: <dialogs, banners, errors, toasts, confirmations, verbatim; or "none">
CONTENT:
<all readable text in reading order, top to bottom, grouped by section, verbatim>
CONTROLS:
<one interactive element per line, as in the rules, top to bottom>
SCROLL: <"more content below", "more above", "both", or "whole page visible">"""

CHANGE_LINE = ('CHANGE: <what changed between the previous and the current screenshot after the last action; '
               '"no visible change" if they look the same>\n')

ASK_SYSTEM = """You are the eyes of a computer-use agent that cannot see the screen. Answer its question about the
screenshot of a web page using only what is visible. Copy any text, value, code, number or date verbatim. If the
answer is not visible on this screen, say "Not visible on the current screen" and say what is visible instead
(e.g. the nearest related section). Never guess. Be concise."""

LOCATE_ACTIONS = {"click": "Click on", "double_click": "Double-click on", "right_click": "Right-click on",
                  "type": "Click into the text field", "scroll": "Move the mouse over", "drag_source": "Press the mouse "
                  "on", "drag_target": "Release the mouse on"}
# UI-Mate's trained first-turn text (UIMateAgent.build_messages, no history), with a one-action instruction
LOCATE_INSTRUCTION = ("\nPlease generate the next move according to the UI screenshot, instruction and previous "
                      "actions.\n\nInstruction: {verb}: {target}. Perform exactly this one action and nothing else. "
                      "If no such element is visible on the screen, do not act: call computer_use with "
                      "action=call_user and say which element is missing and what is visible instead.\n\n"
                      "Previous actions:\nNone")

GROUNDING_ACTIONS = {"left_click", "right_click", "middle_click", "double_click", "triple_click", "mouse_move", "drag"}


@dataclass
class Location:
    coordinate: Optional[tuple[int, int]]  # 0-999 grid; None = not found
    note: str  # UI-Mate's one-line <action> text, or why nothing was found


def _image(b64: str) -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}


def _strip_thinking(text: str) -> str:
    return text.rpartition("</think>")[2].strip()


def parse_location(response: str) -> Location:
    """UI-Mate's reply to a locate instruction -> Location (first computer_use call with a coordinate)."""
    note = extract_action_text(response) or _strip_thinking(response)[:300]
    for call in extract_xml_tool_calls(response):
        action = str(call.get("action", ""))
        coord = call.get("coordinate")
        if action in GROUNDING_ACTIONS and isinstance(coord, (list, tuple)) and len(coord) >= 2:
            try:
                x, y = float(coord[0]), float(coord[1])
            except (TypeError, ValueError):
                continue
            if 0 <= x <= 999 and 0 <= y <= 999:
                return Location((int(round(x)), int(round(y))), note)
        if action in ("call_user", "finished"):
            return Location(None, str(call.get("text") or note or "element not found")[:500])
    return Location(None, note or "the observer returned no location")


def check_describe(text: str, with_change: bool) -> list[str]:
    """Format sections missing from a describe reply (empty = well-formed)."""
    need = ["PAGE:", "ALERTS:", "CONTENT:", "CONTROLS:", "SCROLL:"] + (["CHANGE:"] if with_change else [])
    return [s for s in need if not re.search(rf"^\s*{re.escape(s)}", text, re.MULTILINE)]


class GUIObserver:
    def __init__(self, model: str = "UI-Mate-9B", base_url: str = "http://127.0.0.1:8001/v1",
                 describe_tokens: int = 4096, ask_tokens: int = 1024, locate_tokens: int = 2048,
                 temperature: float = 0.0, request_timeout: float = 600, client=None):
        self.model, self.base_url = model, base_url
        self.describe_tokens, self.ask_tokens, self.locate_tokens = describe_tokens, ask_tokens, locate_tokens
        self.temperature, self.request_timeout = temperature, request_timeout
        self._client_obj = client
        self.locate_system = build_system_prompt()
        self.calls: list[dict] = []

    def reset(self):
        self.calls = []

    def _client(self):
        if self._client_obj is None:
            from openai import OpenAI
            self._client_obj = OpenAI(base_url=self.base_url, api_key="EMPTY", timeout=self.request_timeout,
                                      max_retries=2)
        return self._client_obj

    def _chat(self, kind: str, system: str, content: list, max_tokens: int, thinking: bool, record: dict) -> str:
        start = time.monotonic()
        response = self._client().chat.completions.create(
            model=self.model, max_tokens=max_tokens, temperature=self.temperature,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
            extra_body={"chat_template_kwargs": {"enable_thinking": thinking}})
        text = response.choices[0].message.content or ""
        self.calls.append({"kind": kind, "seconds": time.monotonic() - start,
                           "finish_reason": response.choices[0].finish_reason,
                           "usage": response.usage.model_dump() if response.usage else None,
                           **record, "output": text[:8000]})
        return text

    def describe(self, screenshot_b64: str, previous_b64: Optional[str] = None,
                 last_action: Optional[str] = None, focus: Optional[str] = None) -> str:
        with_change = bool(previous_b64 and last_action)
        content: list = []
        if with_change:
            content += [{"type": "text", "text": "PREVIOUS screenshot (before the last action):"}, _image(previous_b64),
                        {"type": "text", "text": f"Last action: {last_action}\nCURRENT screenshot:"}]
        content.append(_image(screenshot_b64))
        ask = "Report the CURRENT screenshot.\n" + DESCRIBE_FORMAT.format(change=CHANGE_LINE if with_change else "")
        if focus:
            ask += f"\nTranscribe this region in full detail, every value verbatim: {focus}"
        content.append({"type": "text", "text": ask})
        text = _strip_thinking(self._chat("describe", DESCRIBE_SYSTEM, content, self.describe_tokens, False,
                                          {"last_action": last_action, "focus": focus}))
        missing = check_describe(text, with_change)
        if missing:  # one retry with the format restated; keep whichever reply is more complete
            content[-1] = {"type": "text", "text": ask + f"\nYour previous answer lacked {', '.join(missing)}. "
                                                         "Use every section of the format."}
            retry = _strip_thinking(self._chat("describe_retry", DESCRIBE_SYSTEM, content, self.describe_tokens,
                                               False, {"last_action": last_action, "missing": missing}))
            if len(check_describe(retry, with_change)) < len(missing):
                text = retry
        return text or "[The GUI observer returned an empty report.]"

    def ask(self, screenshot_b64: str, question: str) -> str:
        text = self._chat("ask", ASK_SYSTEM, [_image(screenshot_b64), {"type": "text", "text": question}],
                          self.ask_tokens, False, {"question": question})
        return _strip_thinking(text) or "[The GUI observer returned no answer.]"

    def locate(self, screenshot_b64: str, target: str, action: str = "click") -> Location:
        verb = LOCATE_ACTIONS.get(action, "Click on")
        content = [_image(screenshot_b64), {"type": "text", "text": LOCATE_INSTRUCTION.format(verb=verb, target=target)}]
        text = self._chat("locate", self.locate_system, content, self.locate_tokens, True,
                          {"target": target, "action": action})
        location = parse_location(text)
        self.calls[-1]["coordinate"] = location.coordinate
        return location

    def usage_totals(self) -> dict:
        totals = {"calls": len(self.calls), "seconds": 0.0, "prompt_tokens": 0, "completion_tokens": 0}
        by_kind: dict = {}
        for c in self.calls:
            totals["seconds"] += c["seconds"]
            u = c.get("usage") or {}
            totals["prompt_tokens"] += u.get("prompt_tokens") or 0
            totals["completion_tokens"] += u.get("completion_tokens") or 0
            by_kind[c["kind"]] = by_kind.get(c["kind"], 0) + 1
        totals["by_kind"] = by_kind
        totals["locate_not_found"] = sum(1 for c in self.calls if c["kind"] == "locate" and not c.get("coordinate"))
        return totals
