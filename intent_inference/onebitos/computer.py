"""macOS actuator (spec D, extended): the pilot's hands and eyes.

The base OneBitOS agent's executor ceiling is DRAFT — it can only open apps,
files, URLs, and build mailto: drafts. The pilot layer raises that ceiling to
*general computer control* by driving the mouse and keyboard directly, so a
user sending one bit at a time can accomplish anything they could with a
pointer. Every irreversible step is still protected by a reliable one-bit
confirmation (see pilot.py) — the safety story is unchanged, only the reach.

This module is the thin, dumb actuator: take a screenshot, move/click/type.
It knows nothing about goals or safety; it just performs one primitive and
reports success. All intelligence and gating live above it.

Coordinates: Claude reasons over a screenshot we down-scale to `send_width`
pixels. `Screen.to_logical()` maps a click in that image back to the OS's
logical coordinate space (handling both the down-scale and Retina 2x), so the
click lands where Claude intended regardless of display scaling.

Nothing here runs without a real display and macOS Accessibility/Screen-
Recording permission for the controlling terminal; screenshot()/act() raise a
clear error otherwise, and the pilot degrades to reporting rather than acting.
"""

import base64
import io as _io
import time


class ActuatorUnavailable(RuntimeError):
    """Raised when there is no display or input control isn't permitted."""


def _pyautogui():
    try:
        import pyautogui
    except Exception as e:  # pragma: no cover - environment dependent
        raise ActuatorUnavailable(
            "pyautogui is required for computer control: pip install pyautogui"
        ) from e
    pyautogui.FAILSAFE = True   # slam the mouse to a corner to abort
    return pyautogui


class Screen:
    """A captured screenshot plus the mapping back to logical OS coordinates."""

    def __init__(self, png_bytes, sent_width, sent_height, logical_size):
        self.png_bytes = png_bytes
        self.sent_width = sent_width
        self.sent_height = sent_height
        self.logical_w, self.logical_h = logical_size

    @property
    def b64(self):
        return base64.standard_b64encode(self.png_bytes).decode("ascii")

    def to_logical(self, x, y):
        """Map (x, y) in the sent image to logical screen coordinates."""
        lx = x / max(1, self.sent_width) * self.logical_w
        ly = y / max(1, self.sent_height) * self.logical_h
        return int(round(lx)), int(round(ly))


def screenshot(send_width=1280):
    """Grab the screen, downscale to `send_width`, return a Screen.

    The returned image is what Claude sees; its dimensions are reported so the
    model gives coordinates in that space."""
    pg = _pyautogui()
    try:
        img = pg.screenshot()
    except Exception as e:  # pragma: no cover - environment dependent
        raise ActuatorUnavailable(
            "couldn't capture the screen — grant this terminal Screen "
            "Recording permission in System Settings > Privacy & Security"
        ) from e
    logical_size = pg.size()  # logical points, independent of Retina scaling
    w, h = img.size
    if w > send_width:
        new_h = int(round(h * send_width / w))
        img = img.resize((send_width, new_h))
    buf = _io.BytesIO()
    img.save(buf, format="PNG")
    return Screen(buf.getvalue(), img.size[0], img.size[1], logical_size)


# primitive input actions

def _key_names(text):
    """'cmd+space' -> ['command', 'space']; normalises common aliases."""
    alias = {"cmd": "command", "opt": "option", "alt": "option",
             "ctrl": "control", "win": "command", "return": "enter",
             "esc": "escape"}
    parts = [p.strip().lower() for p in text.replace(" ", "").split("+") if p]
    return [alias.get(p, p) for p in parts]


def act(action, screen=None, dry_run=False):
    """Execute one primitive. `action` is the validated dict from the
    computer_action tool. `screen` supplies the coordinate mapping for
    click/move actions. Returns a short human-readable note.

    In dry_run nothing touches the OS — used for scripted end-to-end tests."""
    kind = action["action"]
    if kind in ("done", "give_up", "wait", "screenshot"):
        if kind == "wait" and not dry_run:
            time.sleep(min(5.0, float(action.get("seconds", 1.0))))
        return kind

    if dry_run:
        return f"[dry-run] {kind} {action.get('intent', '')}".strip()

    pg = _pyautogui()

    if kind in ("left_click", "double_click", "right_click", "move"):
        if screen is None or "x" not in action or "y" not in action:
            raise ValueError(f"{kind} needs x, y and a screen mapping")
        x, y = screen.to_logical(action["x"], action["y"])
        pg.moveTo(x, y, duration=0.15)
        if kind == "left_click":
            pg.click(x, y)
        elif kind == "double_click":
            pg.doubleClick(x, y)
        elif kind == "right_click":
            pg.rightClick(x, y)
        return f"{kind} at ({x},{y})"

    if kind == "type":
        pg.typewrite(str(action.get("text", "")), interval=0.02)
        return "typed text"

    if kind == "key":
        keys = _key_names(str(action.get("text", "")))
        if len(keys) == 1:
            pg.press(keys[0])
        elif keys:
            pg.hotkey(*keys)
        return f"key {'+'.join(keys)}"

    if kind == "scroll":
        dy = int(action.get("scroll_dy", 0))
        dx = int(action.get("scroll_dx", 0))
        if dy:
            pg.scroll(dy)
        if dx:
            pg.hscroll(dx)
        return f"scroll dx={dx} dy={dy}"

    raise ValueError(f"unknown action: {kind}")
