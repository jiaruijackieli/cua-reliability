"""pyautogui code for Pointer's GUI tools, ported from upstream agent_executor.py's handlers.

Upstream scales a 1280x720 coordinate space for Claude. Here the coordinate space is a parameter: the Claude
gate keeps 1280x720, the open-model executor uses the 0-999 relative grid its grounding was trained on.
The code strings are executed either by the harness (env.step, executor) or directly on the VM (gate).
"""
from __future__ import annotations

from typing import Callable, Optional

# Upstream _KEY_MAP (shared by executor and gate)
KEY_MAP = {
    "page_down": "pagedown",
    "page_up": "pageup",
    "super_l": "win",
    "super": "command",
    "escape": "esc",
}

GUI_TOOLS = ("click", "type", "scroll", "drag_and_drop", "hotkey", "hold_and_press", "wait", "open",
             "switch_applications", "close_application")

PYAUTOGUI_SLEEP_SENTINEL = "pyautogui.sleep(2); "

SWITCH_APPLICATIONS_TEMPLATE = """import subprocess
import difflib
import pyautogui
import time
pyautogui.press('escape')
time.sleep(0.5)
output = subprocess.check_output(['wmctrl', '-lx']).decode('utf-8').splitlines()
window_titles = [line.split(None, 4)[2] for line in output]
closest_matches = difflib.get_close_matches({app_code!r}, window_titles, n=1, cutoff=0.1)
if closest_matches:
    closest_match = closest_matches[0]
    window_id = None
    for line in output:
        if closest_match in line:
            window_id = line.split()[0]
            break
    if window_id:
        subprocess.run(['wmctrl', '-ia', window_id])
        subprocess.run(['wmctrl', '-ir', window_id, '-b', 'add,maximized_vert,maximized_horz'])
        time.sleep(5)
"""

CLOSE_APPLICATION_TEMPLATE = """import subprocess
import difflib
import time
output = subprocess.check_output(['wmctrl', '-lx']).decode('utf-8').splitlines()
window_titles = [line.split(None, 4)[2] for line in output]
closest_matches = difflib.get_close_matches({app_code!r}, window_titles, n=1, cutoff=0.1)
if closest_matches:
    closest_match = closest_matches[0]
    window_id = None
    for line in output:
        if closest_match in line:
            window_id = line.split()[0]
            break
    if window_id:
        subprocess.run(['wmctrl', '-ic', window_id])
        time.sleep(5)
"""


def scaler(space: tuple[float, float], screen: tuple[int, int] = (1920, 1080)) -> Callable:
    """Map a coordinate in a `space`-sized grid to screen pixels (upstream _scale_xy)."""
    fx, fy = screen[0] / space[0], screen[1] / space[1]

    def scale(coordinate) -> tuple[int, int]:
        return int(float(coordinate[0]) * fx), int(float(coordinate[1]) * fy)
    return scale


def _keys(value) -> list[str]:
    if value is None:
        return []
    keys = [value] if isinstance(value, str) else list(value)
    return [KEY_MAP.get(str(k).lower(), str(k).lower()) for k in keys]


def gui_code(name: str, inp: dict, scale: Callable) -> Optional[str]:
    """The pyautogui program for one GUI tool call, or None if `name` is not a GUI tool."""
    if name == "click":
        x, y = scale(inp.get("coordinate") or [0, 0])
        holds = _keys(inp.get("hold_keys"))
        code = "import pyautogui; "
        code += "".join(f"pyautogui.keyDown({k!r}); " for k in holds)
        code += (f"pyautogui.click(x={x}, y={y}, clicks={int(inp.get('num_clicks', 1))}, "
                 f"button={inp.get('button_type', 'left')!r}); ")
        code += "".join(f"pyautogui.keyUp({k!r}); " for k in holds)
        return code + PYAUTOGUI_SLEEP_SENTINEL
    if name == "type":
        text = inp.get("text", "") or ""
        # Clipboard paste for non-ASCII; pyautogui.write is unreliable for unicode on Linux
        use_clipboard = any(ord(c) > 127 for c in text)
        code = "import pyautogui; import time; "
        if use_clipboard:
            code += ("try:\n"
                     "    import pyperclip\n"
                     "except ImportError:\n"
                     "    import subprocess; subprocess.check_call([subprocess.sys.executable, '-m', 'pip', 'install', "
                     "'pyperclip']); import pyperclip\n")
        if inp.get("coordinate"):
            x, y = scale(inp["coordinate"])
            code += f"pyautogui.click(x={x}, y={y}); time.sleep(0.5); "
        if inp.get("overwrite"):
            code += "pyautogui.hotkey('ctrl', 'a'); pyautogui.press('backspace'); "
        if use_clipboard:
            code += f"pyperclip.copy({text!r}); time.sleep(0.3); pyautogui.hotkey('ctrl', 'v'); "
        else:
            code += f"pyautogui.write({text!r}, interval=0.05); "
        if inp.get("enter"):
            code += "pyautogui.press('enter'); "
        return code + PYAUTOGUI_SLEEP_SENTINEL
    if name == "scroll":
        x, y = scale(inp.get("coordinate") or [0, 0])
        clicks = int(inp.get("clicks", 0))
        code = f"import pyautogui; import time; pyautogui.moveTo(x={x}, y={y}); time.sleep(0.3); "
        code += f"pyautogui.hscroll({clicks}); " if inp.get("shift") else f"pyautogui.vscroll({clicks}); "
        return code + PYAUTOGUI_SLEEP_SENTINEL
    if name == "drag_and_drop":
        sx, sy = scale(inp.get("start_coordinate") or [0, 0])
        ex, ey = scale(inp.get("end_coordinate") or [0, 0])
        holds = _keys(inp.get("hold_keys"))
        code = "import pyautogui; "
        code += "".join(f"pyautogui.keyDown({k!r}); " for k in holds)
        code += f"pyautogui.moveTo(x={sx}, y={sy}); pyautogui.dragTo(x={ex}, y={ey}, duration=1.0, button='left'); "
        code += "".join(f"pyautogui.keyUp({k!r}); " for k in holds)
        return code + PYAUTOGUI_SLEEP_SENTINEL
    if name == "hotkey":
        keys = ", ".join(repr(k) for k in _keys(inp.get("keys")))
        return f"import pyautogui; pyautogui.hotkey({keys}); " + PYAUTOGUI_SLEEP_SENTINEL
    if name == "hold_and_press":
        holds, presses = _keys(inp.get("hold_keys")), _keys(inp.get("press_keys"))
        code = "import pyautogui; "
        code += "".join(f"pyautogui.keyDown({k!r}); " for k in holds)
        code += "".join(f"pyautogui.press({k!r}); " for k in presses)
        code += "".join(f"pyautogui.keyUp({k!r}); " for k in holds)
        return code + PYAUTOGUI_SLEEP_SENTINEL
    if name == "wait":
        return f"import time; time.sleep({float(inp.get('seconds', 1.0))}); "
    if name == "open":
        app = str(inp.get("app_or_filename", ""))
        return ("import pyautogui; import time; pyautogui.hotkey('win'); time.sleep(1); "
                f"pyautogui.write({app!r}); time.sleep(1); pyautogui.press('enter'); time.sleep(5); ")
    if name == "switch_applications":
        return SWITCH_APPLICATIONS_TEMPLATE.format(app_code=str(inp.get("app_code", "")))
    if name == "close_application":
        return CLOSE_APPLICATION_TEMPLATE.format(app_code=str(inp.get("app_code", "")))
    return None
