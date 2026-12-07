"""Pointer's GUI tools on a Playwright page (HAB's browser), replacing the pyautogui code that gui.py sends to a VM.

Same tool names and arguments as upstream (click, type, scroll, drag_and_drop, hotkey, hold_and_press, wait), same
coordinate scaling (a `space`-sized grid onto the 1280x720 viewport). There is no desktop, so the app/window tools
(open, switch_applications, close_application, list_windows) and every shell/file tool do not exist here.
chrome_cdp becomes JavaScript evaluated in the current page (2026-11-11: GUI plus JS on the page).
"""
from __future__ import annotations

import json
import time
from typing import Callable, Optional

from pointer.utils import ToolResult

VIEWPORT = (1280, 720)
PAGE_GUI_TOOLS = ("click", "type", "scroll", "drag_and_drop", "hotkey", "hold_and_press", "wait")
SCROLL_PIXELS_PER_CLICK = 100
JS_RESULT_CHARS = 20_000

# Pointer key names (after gui._keys: lower case, upstream KEY_MAP applied) -> Playwright key names
PLAYWRIGHT_KEYS = {
    "ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift", "win": "Meta", "command": "Meta",
    "cmd": "Meta", "meta": "Meta", "super": "Meta", "esc": "Escape", "escape": "Escape", "enter": "Enter",
    "return": "Enter", "tab": "Tab", "backspace": "Backspace", "delete": "Delete", "del": "Delete",
    "space": " ", "pagedown": "PageDown", "pageup": "PageUp", "home": "Home", "end": "End", "insert": "Insert",
    "left": "ArrowLeft", "right": "ArrowRight", "up": "ArrowUp", "down": "ArrowDown",
    "arrowleft": "ArrowLeft", "arrowright": "ArrowRight", "arrowup": "ArrowUp", "arrowdown": "ArrowDown",
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
}


def pw_key(key: str) -> str:
    key = str(key)
    return PLAYWRIGHT_KEYS.get(key.lower(), key if len(key) == 1 else key[:1].upper() + key[1:])


def _keys(value) -> list[str]:
    if value is None:
        return []
    return [pw_key(k) for k in ([value] if isinstance(value, str) else list(value))]


def scaler(space: tuple[float, float], viewport: tuple[int, int] = VIEWPORT) -> Callable:
    """A coordinate in a `space`-sized grid -> viewport pixels, clamped inside the viewport."""
    fx, fy = viewport[0] / space[0], viewport[1] / space[1]

    def scale(coordinate) -> tuple[int, int]:
        x, y = float(coordinate[0]) * fx, float(coordinate[1]) * fy
        return int(min(max(x, 0), viewport[0] - 1)), int(min(max(y, 0), viewport[1] - 1))
    return scale


class PageHandle:
    """The live HAB page (follows a newly opened tab) plus the Pointer tool implementations on it."""

    def __init__(self, page, context=None):
        self.page, self.context = page, context
        self.gui_actions: list[dict] = []
        if context is not None:
            context.on("page", self._on_new_page)

    def _on_new_page(self, page):
        self.page = page

    def settle(self, prev_url: Optional[str] = None):
        try:
            if prev_url is not None and self.page.url != prev_url:
                self.page.wait_for_load_state("networkidle", timeout=10_000)
            else:
                self.page.wait_for_timeout(300)
        except Exception:
            pass

    def screenshot(self) -> bytes:
        return self.page.screenshot(type="png", full_page=False, timeout=30_000)

    def gui(self, name: str, inp: dict, scale: Callable) -> Optional[str]:
        """Run one GUI tool on the page; returns a one-line record, or None if `name` is not a page GUI tool."""
        if name not in PAGE_GUI_TOOLS:
            return None
        page, mouse, keyboard = self.page, self.page.mouse, self.page.keyboard
        prev_url = page.url
        if name == "click":
            x, y = scale(inp.get("coordinate") or [0, 0])
            holds = _keys(inp.get("hold_keys"))
            button = inp.get("button_type", "left") if inp.get("button_type") in ("left", "right", "middle") else "left"
            for k in holds:
                keyboard.down(k)
            mouse.click(x, y, button=button, click_count=int(inp.get("num_clicks", 1) or 1))
            for k in reversed(holds):
                keyboard.up(k)
            record = f"click({x},{y},{button},n={inp.get('num_clicks', 1)})"
        elif name == "type":
            text = str(inp.get("text", "") or "")
            if inp.get("coordinate"):
                x, y = scale(inp["coordinate"])
                mouse.click(x, y)
                page.wait_for_timeout(300)
            if inp.get("overwrite"):
                keyboard.press("ControlOrMeta+a")  # upstream ctrl+a; Meta on macOS
                keyboard.press("Backspace")
            if any(ord(c) > 127 for c in text):
                keyboard.insert_text(text)  # upstream pastes non-ASCII through the clipboard
            else:
                keyboard.type(text, delay=5)
            if inp.get("enter"):
                keyboard.press("Enter")
            record = f"type({len(text)} chars, enter={bool(inp.get('enter'))})"
        elif name == "scroll":
            x, y = scale(inp.get("coordinate") or [0, 0])
            clicks = int(inp.get("clicks", 0) or 0)
            mouse.move(x, y)
            # Upstream: positive clicks scroll up (or right with shift); wheel deltas are positive down / right
            delta = -clicks * SCROLL_PIXELS_PER_CLICK
            mouse.wheel(0, delta) if not inp.get("shift") else mouse.wheel(delta, 0)
            page.wait_for_timeout(300)
            record = f"scroll({x},{y},{clicks},shift={bool(inp.get('shift'))})"
        elif name == "drag_and_drop":
            sx, sy = scale(inp.get("start_coordinate") or [0, 0])
            ex, ey = scale(inp.get("end_coordinate") or [0, 0])
            holds = _keys(inp.get("hold_keys"))
            for k in holds:
                keyboard.down(k)
            mouse.move(sx, sy)
            mouse.down()
            mouse.move(ex, ey, steps=10)
            mouse.up()
            for k in reversed(holds):
                keyboard.up(k)
            record = f"drag({sx},{sy}->{ex},{ey})"
        elif name == "hotkey":
            keys = _keys(inp.get("keys"))
            if keys:
                keyboard.press("+".join(keys))
            record = f"hotkey({'+'.join(keys)})"
        elif name == "hold_and_press":
            holds, presses = _keys(inp.get("hold_keys")), _keys(inp.get("press_keys"))
            for k in holds:
                keyboard.down(k)
            for k in presses:
                keyboard.press(k)
            for k in reversed(holds):
                keyboard.up(k)
            record = f"hold_and_press({'+'.join(holds)}:{','.join(presses)})"
        else:  # wait
            seconds = min(float(inp.get("seconds", 1.0) or 1.0), 30.0)
            time.sleep(seconds)
            record = f"wait({seconds})"
        self.settle(prev_url)
        self.gui_actions.append({"tool": name, "record": record, "url": self.page.url, "t": time.time()})
        return record

    def javascript(self, code: str) -> ToolResult:
        """chrome_cdp on HAB: evaluate `code` in the current page. A bare expression or a function body both work."""
        code = str(code or "").strip()
        if not code:
            return ToolResult(error="code is empty")
        try:
            try:
                value = self.page.evaluate(code)
            except Exception as first:  # statements with `return` need a function wrapper
                if "Illegal return" not in str(first) and "Unexpected" not in str(first):
                    raise
                value = self.page.evaluate(f"() => {{ {code} }}")
        except Exception as e:
            return ToolResult(error=f"JavaScript error: {str(e)[:2000]}")
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        if len(text) > JS_RESULT_CHARS:
            text = text[:JS_RESULT_CHARS] + f"\n... [truncated — {len(text)} chars]"
        return ToolResult(output=text)
