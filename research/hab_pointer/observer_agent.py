"""The `observer` arms: Pointer on HealthAdminBench with a separate GUI observer model.

executor_view="text"  (arm observer, 11-28): observing split from thinking, as described below.
executor_view="both"  (arm observer-both, 11-29): HybridExecutor = the pointer executor unchanged (screenshot every
    step, its own 0-999 coordinates, page JS, screenshot tool) plus the observer's text report of the same screen each
    step and the look / ask tools. The observer only reports; it does not ground. (The text arm scored 17.8%, 0/10 on
    pointer10, mostly from UI-Mate's grounding misses.)
executor_view="lead"  (arm observer-lead, 11-29): ObserverLedExecutor = "both" with the roles split: the executor
    understands the page from the observer's report (and ask / look), and uses the screenshot only to aim its own
    clicks, drags and text entry. Report before screenshot each step, only the newest screenshot kept, no page JS.

Text view:

    --agent-module hab_pointer.observer_agent --agent pointer-observer --model Qwen3.8-27B \
        --agent-setting base_url=http://127.0.0.1:8000/v1 --agent-setting observer_url=http://127.0.0.1:8001/v1

Same as the pointer arm (hab_pointer/agent.py): Claude feasibility gate and milestone planner (both still see
screenshots, unchanged so the arms differ only in the executor), HAB step cap and wall limit, one harness step = one
GUI action. What changes is the executor:

- The THINKER (Qwen3.8-27B, text only) never receives an image. Each step starts with the GUI observer's text report
  of the screen (<observation>: PAGE, CHANGE since the last action, ALERTS, CONTENT verbatim, CONTROLS with their
  current values, SCROLL). Its GUI tools take element descriptions instead of coordinates.
- The OBSERVER (UI-Mate-9B by default, its own endpoint; observer.py) is the only model that sees the screen. It
  writes the reports, answers the thinker's `ask` questions, and grounds every target (`locate`) to a 0-999
  coordinate in its own trained computer_use format. A target it cannot find is not acted on (an error to the
  thinker, which stays in the step).
- No page JavaScript (chrome_cdp) and no screenshot tool: everything the thinker knows about the page comes from the
  observer. hotkey / hold_and_press / wait / plan tools / done / fail are upstream's.
- The 5 most recent observations stay in the thinker's context in full (as the pointer executor keeps 5 images);
  older ones are replaced by a placeholder. ask/look answers stay (compaction handles length as before).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from agents.ui_mate_agent import process_image
from pointer import tools as ptools
from pointer.prompts import CONSOLIDATED_EXECUTOR_SYSTEM_PROMPT
from pointer.types import AgentState
from pointer.utils import ToolResult
from pointer_harness import executor as pexec
from pointer_harness.plan_view import render, view_note

from harness.agents.registry import AgentSpec
from harness.prompts import ActionSpace, ObservationMode

from .agent import ENV_NOTE, EXECUTOR_NOTE, HABExecutor, PointerHABAgent, executor_functions
from .observer import GUIObserver
from .page import PAGE_GUI_TOOLS, PageHandle, scaler

logger = logging.getLogger("hab_pointer.observer")

SPACE = (999, 999)  # the observer's grid
CENTER = (500, 500)
SCROLL_DEFAULT = 5
OBS_OPEN, OBS_CLOSE = "<observation", "</observation>"
REMOVED_OBSERVATION_TEXT = "[older observation removed]"
GUI_RESULT_TEXT = "GUI action submitted. Its result will be in the next observation."

TARGET = ("Which element: its visible text exactly as the observer reported it, its kind (button, link, tab, field, "
          "dropdown, checkbox, row, ...) and, when the text is not unique, its section or position, e.g. 'the "
          "\"Submit Request\" button at the bottom of the Prior Authorization form'.")


def _fn(name: str, description: str, properties: dict, required: list) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def thinker_functions() -> list[dict]:
    keys = {"type": "array", "items": {"type": "string"}}
    gui = [
        _fn("click", "Click an element on the page. The GUI observer finds the element you describe on the current "
            "screen and clicks its center; if it cannot find it, nothing is clicked and you get an error.",
            {"target": {"type": "string", "description": TARGET},
             "num_clicks": {"type": "integer", "description": "1=single (default), 2=double, 3=triple."},
             "button_type": {"type": "string", "enum": ["left", "middle", "right"], "description": "Default left."},
             "hold_keys": {**keys, "description": "Keys to hold while clicking, e.g. ['ctrl']."}},
            ["target"]),
        _fn("type", "Type text. With `target`, the observer finds that input field and it is clicked first to focus "
            "it; without, the text goes to the element that already has focus.",
            {"text": {"type": "string", "description": "The exact text to type."},
             "target": {"type": "string", "description": "Optional: the field to type into. " + TARGET},
             "overwrite": {"type": "boolean", "description": "Select all + delete the field's text first. Default false."},
             "enter": {"type": "boolean", "description": "Press Enter after typing. Default false."}},
            ["text"]),
        _fn("scroll", "Scroll the page, or the scrollable element you name (a list, panel or dialog).",
            {"direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
             "amount": {"type": "integer", "description": f"Wheel clicks (~100 px each). Default {SCROLL_DEFAULT}."},
             "target": {"type": "string", "description": "Optional: the element to scroll over; default the middle "
                                                          "of the page. " + TARGET}},
            ["direction"]),
        _fn("drag_and_drop", "Drag one element and drop it on another; the observer finds both.",
            {"source": {"type": "string", "description": "The element to drag. " + TARGET},
             "destination": {"type": "string", "description": "Where to drop it. " + TARGET},
             "hold_keys": {**keys, "description": "Keys to hold during the drag."}},
            ["source", "destination"]),
    ]
    upstream = {t.schema["name"]: t.schema for t in pexec.EXECUTOR_TOOLS}
    keyboard = [_fn(n, upstream[n]["description"], upstream[n]["input_schema"]["properties"],
                    upstream[n]["input_schema"].get("required", [])) for n in ("hotkey", "hold_and_press", "wait")]
    eyes = [
        _fn("look", "Get a fresh, complete report of the current screen from the GUI observer (the same format as "
            "the report at the start of each step). Use `focus` to have one region transcribed in full detail.",
            {"focus": {"type": "string", "description": "Optional: the region to transcribe in full detail, e.g. "
                                                        "'the Insurance section' or 'the claim lines table'."}}, []),
        _fn("ask", "Ask the GUI observer a question about the current screen. It answers only from what is visible, "
            "copying text and values verbatim, or says the answer is not visible. Use it to read exact values "
            "(IDs, codes, dates, amounts) before you use them, to find where something is, and to verify results.",
            {"question": {"type": "string", "description": "One specific question about the current screen."}},
            ["question"]),
    ]
    rest = [_fn(n, upstream[n]["description"], upstream[n]["input_schema"]["properties"],
                upstream[n]["input_schema"].get("required", [])) for n in (*pexec.PLAN_TOOLS, "done", "fail")]
    return gui + keyboard + eyes + rest


THINKER_TOOL_NAMES = {"click", "type", "scroll", "drag_and_drop", "hotkey", "hold_and_press", "wait", "look", "ask",
                      *pexec.PLAN_TOOLS, "done", "fail"}
TARGET_ACTIONS = ("click", "type", "scroll", "drag_and_drop")
KEY_ACTIONS = ("hotkey", "hold_and_press", "wait")

# Upstream executor-prompt lines about seeing the screen / coordinates -> the thinker's situation (each asserted)
THINKER_PROMPT_EDITS = (
    ("- Screen coordinates are in a 1280x720 coordinate space.",
     "- You cannot see the screen and never give coordinates: a GUI observer model reports the screen to you as "
     "text and finds the elements you name."),
    ("- Be precise with click coordinates — aim for the center of buttons/elements.",
     "- Name each target precisely: its visible text as the observer reported it, its kind and, when the text is "
     "not unique, its section or position."),
    ("- Examine the screenshot carefully before acting.",
     "- Read the observer's report carefully before acting; `ask` reads exact values, `look` gives a fresh report."),
    ("- `click` — Click at a coordinate.", "- `click` — Click an element you name."),
    ("- `scroll` — Scroll at a coordinate. Positive `clicks` scrolls up (or right with shift=true), negative scrolls "
     "down (or left).", "- `scroll` — Scroll the page (or a named element) up, down, left or right."),
    ("- `drag_and_drop` — Drag from a start coordinate to an end coordinate,",
     "- `drag_and_drop` — Drag one named element onto another,"),
    ("- `screenshot` — Capture a fresh screenshot of the desktop.",
     "- `look` — Get a fresh text report of the screen from the GUI observer; `ask` — ask it one question about "
     "the screen."),
)

THINKER_NOTE = ENV_NOTE + """
Your tools here: click, type, scroll, drag_and_drop, hotkey, hold_and_press, wait, look, ask, the milestone tools,
done and fail. There is no screenshot and no JavaScript tool.

#### You cannot see the screen
A separate GUI observer model looks at the screen for you. Each step starts with its report in an <observation>
block: PAGE, CHANGE (what your last action changed), ALERTS (dialogs, errors, confirmations), CONTENT (the visible
text, verbatim), CONTROLS (interactive elements with their current values) and SCROLL (is there more above/below).
The observer only reports: it does not know the task, and as a smaller model it can miss or misread things.
- Refer to elements by the text the observer reported; the observer must find your target on the current screen,
  and a GUI action on a target it cannot find is not executed (you get an error and can try again).
- Copy values (IDs, member numbers, codes, dates, amounts) only from a report or an `ask` answer, never from memory
  of the task wording alone; when a value matters, confirm it with `ask` before you type it or rely on it.
- Content outside the visible area is not in the report: scroll (see SCROLL) or `ask` where something is.
- After saving or submitting, check CHANGE and ALERTS (or `ask`) for the confirmation before marking a milestone done."""


def thinker_system_prompt(functions: list[dict]) -> str:
    prompt = CONSOLIDATED_EXECUTOR_SYSTEM_PROMPT
    for old, new in THINKER_PROMPT_EDITS:
        assert old in prompt, f"executor prompt edit not found: {old[:60]!r}"
        prompt = prompt.replace(old, new)
    return pexec.system_prompt(functions, prompt)


def scroll_input(direction: str, amount: int, coordinate) -> dict:
    """direction/amount -> page.gui's scroll input (positive clicks = wheel up; shift = horizontal, positive = left)."""
    n = max(1, int(amount or SCROLL_DEFAULT))
    clicks = {"up": n, "down": -n, "left": n, "right": -n}[direction]
    return {"coordinate": list(coordinate), "clicks": clicks, "shift": direction in ("left", "right")}


class ThinkerExecutor(pexec.OpenExecutor):
    """The pointer executor's loop with text-only input: the GUI observer reports the screen and grounds targets."""

    def __init__(self, model: str, base_url: str, observer: GUIObserver, observations_to_keep: int = 5, **kwargs):
        self.observer = observer
        super().__init__(model, base_url, **kwargs)
        self.observations_to_keep = observations_to_keep
        self.scale = scaler(SPACE)
        self.functions = thinker_functions()
        assert {f["function"]["name"] for f in self.functions} == THINKER_TOOL_NAMES
        self.system = thinker_system_prompt(self.functions) + THINKER_NOTE + view_note(self.plan_view)
        self.page: Optional[PageHandle] = None

    def reset(self):
        super().reset()
        self.calls: list[dict] = []
        self.observations: list[dict] = []  # per step: the report the thinker got
        self.current_b64: Optional[str] = None  # the screenshot the latest report / answer was made from
        self.previous_b64: Optional[str] = None  # the screenshot before the last GUI action
        self.last_action: Optional[str] = None
        self._step = 0
        if getattr(self, "observer", None) is not None:
            self.observer.reset()

    # -- context ---------------------------------------------------------------------

    def step_blocks(self, instruction: str, state: AgentState, screenshot_b64: str) -> list[dict]:
        self._step = state.step_count
        self.current_b64 = screenshot_b64
        report = self.observer.describe(screenshot_b64, self.previous_b64, self.last_action)
        self.observations.append({"step": state.step_count, "last_action": self.last_action, "report": report})
        text = "\n".join([f"Task: {instruction}", f"\nPlan:\n{render(state.plan, self.plan_view)}",
                          "Decide what action to take next using your available tools.",
                          "The GUI observer's report of the current screen:"])
        return [{"type": "text", "text": text},
                {"type": "text", "text": f'{OBS_OPEN} step="{state.step_count}">\n{report}\n{OBS_CLOSE}'}]

    def build_messages(self) -> list[dict]:
        messages = super().build_messages()
        blocks = [b for m in messages if m["role"] == "user" for b in m["content"]
                  if b.get("type") == "text" and b["text"].startswith(OBS_OPEN)]
        for block in blocks[:max(0, len(blocks) - self.observations_to_keep)]:
            block["text"] = REMOVED_OBSERVATION_TEXT
        assert not any(b.get("type") == "image_url" for m in messages if m["role"] == "user"
                       for b in m["content"]), "the thinker must not receive images"
        return messages

    # -- tools ---------------------------------------------------------------------------

    def _dispatch(self, call: dict, state: AgentState):
        action, result, extra = self._dispatch_one(call, state)
        self.calls.append({"step": state.step_count, "tool": call["name"],
                           "milestone": state.plan.current_milestone_idx if state.plan else None,
                           "input": json.dumps(call["input"], default=str)[:4000], "parse_error": call["error"],
                           "result": (result.error and f"Error: {result.error}" or result.output or "")[:2000],
                           **extra})
        return action, result

    def _fresh(self) -> str:
        self.current_b64 = process_image(self.page.screenshot())
        return self.current_b64

    def _locate(self, target: str, kind: str):
        target = str(target or "").strip()
        if not target:
            return None, "no target given"
        loc = self.observer.locate(self.current_b64, target, kind)
        return loc.coordinate, loc.note

    def _dispatch_one(self, call: dict, state: AgentState) -> tuple[Any, ToolResult, dict]:
        name, inp = call["name"], call["input"]
        if call["error"]:
            return None, ToolResult(error=call["error"]), {}
        if name in ("done", "fail") or name in pexec.PLAN_TOOLS:
            action, result = super()._dispatch(call, state)
            return action, result, {}
        if name == "look":
            report = self.observer.describe(self._fresh(), focus=inp.get("focus") or None)
            return None, ToolResult(output=f"{OBS_OPEN} fresh>\n{report}\n{OBS_CLOSE}"), {}
        if name == "ask":
            question = str(inp.get("question") or "").strip()
            if not question:
                return None, ToolResult(error="question is empty"), {}
            return None, ToolResult(output=f"Observer: {self.observer.ask(self._fresh(), question)}"), {}
        if name in KEY_ACTIONS:
            record = self.page.gui(name, inp, self.scale)
            return self._acted(record, f"{name} {json.dumps(inp, default=str)}"), ToolResult(
                output=GUI_RESULT_TEXT), {"record": record}
        if name not in TARGET_ACTIONS:
            self.unknown_tools.append(name)
            return None, ToolResult(error=f"Unknown tool: {name}"), {}
        return self._target_action(name, inp)

    def _not_found(self, target: str, note: str, extra: dict):
        extra["not_found"] = target
        return None, ToolResult(error=f"Not executed: the GUI observer did not find {target!r} on the current "
                                      f"screen. Observer: {note}"), extra

    def _target_action(self, name: str, inp: dict):
        extra: dict = {}
        if name == "click":
            button = inp.get("button_type") if inp.get("button_type") in ("left", "middle", "right") else "left"
            clicks = int(inp.get("num_clicks") or 1)
            kind = "right_click" if button == "right" else "double_click" if clicks == 2 else "click"
            xy, note = self._locate(inp.get("target"), kind)
            extra.update(coordinate=xy, observer_note=note)
            if xy is None:
                return self._not_found(str(inp.get("target")), note, extra)
            record = self.page.gui("click", {"coordinate": list(xy), "button_type": button, "num_clicks": clicks,
                                             "hold_keys": inp.get("hold_keys")}, self.scale)
            how = {1: "click", 2: "double-click", 3: "triple-click"}.get(clicks, f"{clicks}x click")
            desc = f"{'' if button == 'left' else button + ' '}{how} on {inp['target']!r}" + (
                f" holding {inp['hold_keys']}" if inp.get("hold_keys") else "")
        elif name == "type":
            text = str(inp.get("text", "") or "")
            gui_inp = {"text": text, "overwrite": bool(inp.get("overwrite")), "enter": bool(inp.get("enter"))}
            target = str(inp.get("target") or "").strip()
            if target:
                xy, note = self._locate(target, "type")
                extra.update(coordinate=xy, observer_note=note)
                if xy is None:
                    return self._not_found(target, note, extra)
                gui_inp["coordinate"] = list(xy)
            record = self.page.gui("type", gui_inp, self.scale)
            desc = (f"type {text[:300]!r} into {target!r}" if target else f"type {text[:300]!r} into the focused "
                    "element") + (" (field cleared first)" if gui_inp["overwrite"] else "") + (
                    " then Enter" if gui_inp["enter"] else "")
        elif name == "scroll":
            direction = str(inp.get("direction") or "down").lower()
            if direction not in ("up", "down", "left", "right"):
                return None, ToolResult(error=f"direction must be up, down, left or right, not {direction!r}"), extra
            target = str(inp.get("target") or "").strip()
            xy = CENTER
            if target:
                xy, note = self._locate(target, "scroll")
                extra.update(coordinate=xy, observer_note=note)
                if xy is None:
                    return self._not_found(target, note, extra)
            record = self.page.gui("scroll", scroll_input(direction, inp.get("amount"), xy), self.scale)
            desc = f"scroll {direction} {inp.get('amount') or SCROLL_DEFAULT}" + (f" over {target!r}" if target else "")
        else:  # drag_and_drop
            src, note1 = self._locate(inp.get("source"), "drag_source")
            dst, note2 = (None, "") if src is None else self._locate(inp.get("destination"), "drag_target")
            extra.update(coordinate=src, destination_coordinate=dst, observer_note=f"{note1} / {note2}")
            if src is None:
                return self._not_found(str(inp.get("source")), note1, extra)
            if dst is None:
                return self._not_found(str(inp.get("destination")), note2, extra)
            record = self.page.gui("drag_and_drop", {"start_coordinate": list(src), "end_coordinate": list(dst),
                                                     "hold_keys": inp.get("hold_keys")}, self.scale)
            desc = f"drag {inp['source']!r} onto {inp['destination']!r}"
        extra["record"] = record
        return self._acted(record, desc), ToolResult(output=GUI_RESULT_TEXT), extra

    def _acted(self, record: str, description: str) -> str:
        """A GUI action ran: the next report compares against the screenshot it was aimed at."""
        self.previous_b64, self.last_action = self.current_b64, description
        return record


HYBRID_NOTE = """

#### GUI observer report
Each step gives you the screenshot AND a text report of the same screen from a separate GUI observer model, in an
<observation> block: PAGE, CHANGE (what your last action changed, comparing the screenshots before and after it),
ALERTS (dialogs, errors, confirmations), CONTENT (the visible text, verbatim), CONTROLS (interactive elements with
their current values) and SCROLL (is there more above/below). Use it as a second reading of the screen: to read exact
values (IDs, codes, dates, amounts), to notice when an action had no effect, and to catch alerts. It does not know the
task and, as a smaller model, can miss or misread things: when it disagrees with the screenshot, trust the screenshot
(or `ask` it a specific question). You still act yourself with coordinates on the screenshot. Extra tools: `look`
(a fresh full report, optionally focused on one region) and `ask` (one question about the current screen)."""


class HybridExecutor(HABExecutor):
    """The pointer executor unchanged (screenshot, coordinates, page JS) plus the GUI observer's text report each step
    and its look / ask tools (executor_view="both", 11-29)."""

    def __init__(self, model: str, base_url: str, observer: GUIObserver, observations_to_keep: int = 5, **kwargs):
        self.observer = observer
        super().__init__(model, base_url, **kwargs)
        self.observations_to_keep = observations_to_keep
        eyes = [f for f in thinker_functions() if f["function"]["name"] in ("look", "ask")]
        self.functions = executor_functions() + eyes
        self.system = pexec.system_prompt(self.functions) + EXECUTOR_NOTE + HYBRID_NOTE + view_note(self.plan_view)

    def reset(self):
        super().reset()
        self.observations: list[dict] = []
        self.current_b64: Optional[str] = None
        self.previous_b64: Optional[str] = None
        self.last_action: Optional[str] = None
        if getattr(self, "observer", None) is not None:
            self.observer.reset()

    def step_blocks(self, instruction: str, state: AgentState, screenshot_b64: str) -> list[dict]:
        blocks = super().step_blocks(instruction, state, screenshot_b64)
        self.current_b64 = screenshot_b64
        report = self.observer.describe(screenshot_b64, self.previous_b64, self.last_action)
        self.observations.append({"step": state.step_count, "last_action": self.last_action, "report": report})
        return blocks + [{"type": "text", "text": "The GUI observer's report of the same screen:"},
                         {"type": "text", "text": f'{OBS_OPEN} step="{state.step_count}">\n{report}\n{OBS_CLOSE}'}]

    def build_messages(self) -> list[dict]:
        messages = super().build_messages()
        blocks = [b for m in messages if m["role"] == "user" for b in m["content"]
                  if b.get("type") == "text" and b["text"].startswith(OBS_OPEN)]
        for block in blocks[:max(0, len(blocks) - self.observations_to_keep)]:
            block["text"] = REMOVED_OBSERVATION_TEXT
        return messages

    def _dispatch_one(self, call: dict, state: AgentState):
        name, inp = call["name"], call["input"]
        if not call["error"] and name == "look":
            self.current_b64 = process_image(self.page.screenshot())
            report = self.observer.describe(self.current_b64, focus=inp.get("focus") or None)
            return None, ToolResult(output=f"{OBS_OPEN} fresh>\n{report}\n{OBS_CLOSE}")
        if not call["error"] and name == "ask":
            question = str(inp.get("question") or "").strip()
            if not question:
                return None, ToolResult(error="question is empty")
            self.current_b64 = process_image(self.page.screenshot())
            return None, ToolResult(output=f"Observer: {self.observer.ask(self.current_b64, question)}")
        action, result = super()._dispatch_one(call, state)
        if not call["error"] and name in PAGE_GUI_TOOLS:  # the next report says what this action changed
            self.previous_b64 = self.current_b64
            self.last_action = f"{name} {json.dumps(inp, default=str)[:300]} (coordinates on a 0-999 grid)"
        return action, result


LEAD_TOOL_NAMES = (set(PAGE_GUI_TOOLS) | {"screenshot", "look", "ask", "done", "fail"} | set(pexec.PLAN_TOOLS))
LEAD_SCREENSHOT_SCHEMA = {
    "type": "function", "function": {
        "name": "screenshot",
        "description": "Capture a fresh screenshot of the browser page, for aiming only: use it when the page may "
                       "have moved since the last screenshot (a dialog opened, the page scrolled) and you need "
                       "accurate coordinates. To learn what an action did or what the page says, use `look` or `ask`.",
        "parameters": {"type": "object", "properties": {}, "required": []}}}

# Upstream executor-prompt lines about reading the screenshot -> the observer-led roles (each asserted)
LEAD_PROMPT_EDITS = pexec.PROMPT_EDITS + (
    ("- Examine the screenshot carefully before acting.",
     "- Read the GUI observer's report carefully before acting: it is how you understand the page. Use the "
     "screenshot only to aim your GUI actions."),
    ("- `screenshot` — Capture a fresh screenshot of the desktop. Use after any step that likely changed the GUI "
     "(reopening an app, a long wait, a recent code edit) or when your last view looks stale.",
     "- `screenshot` — Capture a fresh screenshot, for aiming only (the page moved and you need accurate "
     "coordinates). `look` gives a fresh text report of the screen; `ask` asks the observer one question."),
)

LEAD_NOTE = ENV_NOTE + """
Your tools here: click, type, scroll, drag_and_drop, hotkey, hold_and_press, wait, screenshot, look, ask, the
milestone tools, done and fail. There is no JavaScript tool.

#### Two views of the screen, with different jobs
Each step gives you a text report of the screen from a separate GUI observer model, in an <observation> block,
followed by the current screenshot.

1. UNDERSTAND the page from the observer, not from the screenshot. The report has PAGE, CHANGE (what your last
   action changed, comparing the screenshots before and after it), ALERTS (dialogs, errors, confirmations), CONTENT
   (the visible text, verbatim), CONTROLS (interactive elements with their current values) and SCROLL (is there
   more above/below). Decide where you are, what the page says, what a field holds, whether your last action
   worked and what to do next from this report.
   - Copy values (IDs, member numbers, codes, dates, amounts, names) from the report or from an `ask` answer, not
     from the screenshot. When a value you need is not in the report, or matters for the task, `ask` for it before
     you type it or rely on it.
   - `look` gets a fresh full report (with `focus`, one region transcribed in full detail); `ask` asks one specific
     question about the current screen. Use them freely: they are cheap and they are your reading tools.
   - The observer does not know the task and can miss or misread things. If the report looks incomplete or
     contradicts itself, `ask` a specific question or `look` with a focus; do not read the answer off the
     screenshot instead.
   - After saving or submitting, confirm from CHANGE and ALERTS (or `ask`) before marking a milestone done.

2. AIM with the screenshot. Choose the element from the report, then find that element on the screenshot and give
   coordinates (0-999 grid) at its center. Use the screenshot to make sure each click, drag and text entry
   lands right: the right row or link among similar ones, the input box itself rather than its label, the drag's
   start and end points, a checkbox or radio button and not the text beside it. If the target is not on the
   screenshot, scroll first. After a GUI action, the next report's CHANGE tells you whether it took effect; if it
   says "no visible change", re-aim on the new screenshot."""

LEAD_GUI_RESULT_TEXT = ("GUI action submitted. The next observer report (CHANGE) will say what it did; the next "
                        "screenshot is for aiming the action after it.")


def lead_functions() -> list[dict]:
    eyes = [f for f in thinker_functions() if f["function"]["name"] in ("look", "ask")]
    functions = [LEAD_SCREENSHOT_SCHEMA if f["function"]["name"] == "screenshot" else f
                 for f in executor_functions() if f["function"]["name"] != "chrome_cdp"] + eyes
    assert {f["function"]["name"] for f in functions} == LEAD_TOOL_NAMES
    return functions


def lead_system_prompt(functions: list[dict]) -> str:
    prompt = CONSOLIDATED_EXECUTOR_SYSTEM_PROMPT
    for old, new in LEAD_PROMPT_EDITS:
        assert old in prompt, f"executor prompt edit not found: {old[:60]!r}"
        prompt = prompt.replace(old, new)
    return pexec.system_prompt(functions, prompt)


class ObserverLedExecutor(HybridExecutor):
    """executor_view="lead" (11-29): the observer's report is the executor's reading of the page, the screenshot only
    aims its GUI actions. Differences from HybridExecutor ("both"):
    - prompt: understand from the report / ask / look, aim with the screenshot (LEAD_NOTE, LEAD_PROMPT_EDITS);
    - each step's turn puts the report before the screenshot, which is labelled as being for aiming;
    - only the newest screenshot stays in context (images_to_keep 1; older steps are remembered through the 5
      newest reports), so the page's history is the observer's text;
    - no page JavaScript (chrome_cdp was the executor's own reading channel: 51 calls vs 1 `ask` in observer-both);
    - a fresh `screenshot` also becomes the "before" image of the next CHANGE comparison."""

    def __init__(self, model: str, base_url: str, observer: GUIObserver, observations_to_keep: int = 5,
                 images_to_keep: int = 1, **kwargs):
        super().__init__(model, base_url, observer, observations_to_keep=observations_to_keep,
                         images_to_keep=images_to_keep, **kwargs)
        self.functions = lead_functions()
        self.system = lead_system_prompt(self.functions) + LEAD_NOTE + view_note(self.plan_view)

    def step_blocks(self, instruction: str, state: AgentState, screenshot_b64: str) -> list[dict]:
        self.current_b64 = screenshot_b64
        report = self.observer.describe(screenshot_b64, self.previous_b64, self.last_action)
        self.observations.append({"step": state.step_count, "last_action": self.last_action, "report": report})
        text = "\n".join([f"Task: {instruction}", f"\nPlan:\n{render(state.plan, self.plan_view)}",
                          "Decide what action to take next using your available tools.",
                          "The GUI observer's report of the current screen (read the page from this):"])
        return [{"type": "text", "text": text},
                {"type": "text", "text": f'{OBS_OPEN} step="{state.step_count}">\n{report}\n{OBS_CLOSE}'},
                {"type": "text", "text": "The current screenshot, for aiming your GUI actions:"},
                pexec._image(screenshot_b64)]

    def _dispatch_one(self, call: dict, state: AgentState):
        name = call["name"]
        if not call["error"] and name not in LEAD_TOOL_NAMES:
            self.unknown_tools.append(name)
            return None, ToolResult(error=f"Unknown tool: {name}")
        action, result = super()._dispatch_one(call, state)
        if call["error"]:
            return action, result
        if name in PAGE_GUI_TOOLS and result.output == pexec.GUI_RESULT_TEXT:
            result = ToolResult(output=LEAD_GUI_RESULT_TEXT)
        elif name == "screenshot" and result.base64_data:
            self.current_b64 = result.base64_data
        return action, result


EXECUTOR_VIEWS = ("text", "both", "lead")
ARM_NAMES = {"text": "observer", "both": "observer-both", "lead": "observer-lead"}
EXECUTORS = {"text": ThinkerExecutor, "both": HybridExecutor, "lead": ObserverLedExecutor}


class ObserverPointerHABAgent(PointerHABAgent):
    """executor_view text: text-only thinker, the observer grounds targets (11-28). both: the pointer executor with
    the screenshot and its own coordinates, plus the observer's report and look / ask (11-29). lead: as both, but
    the executor reads the page from the observer and uses the screenshot only to aim (11-29)."""

    def __init__(self, name: str = "ObserverPointerHABAgent", model: str = "Qwen3.8-27B",
                 base_url: str = "http://127.0.0.1:8000/v1", observer_model: str = "UI-Mate-9B",
                 observer_url: str = "http://127.0.0.1:8001/v1", observations_to_keep: int = 5,
                 executor_view: str = "text", **kwargs):
        if executor_view not in EXECUTOR_VIEWS:
            raise ValueError(f"executor_view must be one of {EXECUTOR_VIEWS}, got {executor_view!r}")
        super().__init__(name=name, model=model, base_url=base_url, **kwargs)
        self.observer_model, self.observer_url, self.executor_view = observer_model, observer_url, executor_view
        self.observer = GUIObserver(observer_model, observer_url)
        self.executor = EXECUTORS[executor_view](model, base_url, self.observer, observations_to_keep=observations_to_keep,
                            plan_view=self.plan_view, **self.executor_kwargs)

    def step_extra(self) -> dict:
        ex = self.executor
        last = ex.observations[-1] if ex.observations else {}
        return {"observation": last.get("report", "")[:6000], "last_action": last.get("last_action")}

    def extra_report(self) -> dict:
        return {"arm": ARM_NAMES[self.executor_view],
                "executor_view": self.executor_view, "observer_model": self.observer_model, "observer_url": self.observer_url,
                "observer_usage": self.observer.usage_totals(), "observer_calls": self.observer.calls,
                "observations": self.executor.observations}


AGENT_SPECS = [
    AgentSpec("pointer-observer", "hab_pointer.observer_agent:ObserverPointerHABAgent", model_id=None,
              transport="pointer-vllm+observer-vllm+bedrock",
              forced_observation_mode=ObservationMode.SCREENSHOT_ONLY, forced_action_space=ActionSpace.COORDINATE),
]
