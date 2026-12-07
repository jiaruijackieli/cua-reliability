"""The casefile arm's hands and eyes on HAB's Playwright page.

Observation = accessibility-tree text (HAB's own build_axtree_text: elements carry their data-testid or a generated
id in [brackets]) + a 1280x720 screenshot. Actions address elements by those ids (HAB's DOM action space) with a
coordinate fallback. One *step* = one model decision that acts on the page, possibly a batch of actions, as in HAB's
multi-action DOM mode (--max-actions-per-step): the batch runs in order and stops at the first failure or URL change.

Every action is recorded (self.log) for auditing. There is no JavaScript tool: the agent reads only what the page
shows (the accessibility tree is the page's visible text and controls).
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional
from urllib.parse import urlparse

from harness.environment import _element_selector
from harness.real_obs import build_axtree_text

VIEWPORT = (1280, 720)
AXTREE_CHARS = 60_000
ACTION_TIMEOUT_MS = 8_000
LINE_RE = re.compile(r"^\s*\[([^\]]+)\]\s+(\S+)\s*(.*)$")

KINDS = ("click", "fill", "press", "goto", "back", "scroll", "click_xy", "type_text", "wait")
# Actions that change what is on the page (vs. pure navigation). Used by the phase guards.
WRITE_KINDS = {"fill", "type_text", "press"}


class ActionError(Exception):
    pass


class Browser:
    def __init__(self, page, context=None, base_url: str = "http://localhost:3002"):
        self.page, self.context = page, context
        self.origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
        self.log: list[dict] = []
        self.labels: dict[str, str] = {}  # element id -> "role 'name'" from the latest observation
        # Interaction record (scripts/casefile_viewer.py): with shot_dir set, every action gets a screenshot taken
        # just before it runs (act_SSS_N.png, target already scrolled into view) plus its target's viewport box /
        # point, each batch ends with act_SSS_after.png, and each log entry is appended to actions.jsonl as it
        # happens (a hung task keeps its record). None of this is shown to the model.
        self.shot_dir = None
        self.step = 0
        if context is not None:
            context.on("page", self._on_new_page)

    def _on_new_page(self, page):
        self.page = page
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except Exception:
            pass

    # -- observation ------------------------------------------------------------------------------------------

    def settle(self, prev_url: Optional[str] = None):
        try:
            self.page.wait_for_load_state("networkidle", timeout=6_000)
        except Exception:
            pass
        # client-side routing renders after networkidle; give React a moment, longer after a URL change
        self.page.wait_for_timeout(1200 if prev_url is not None and self.page.url != prev_url else 500)

    def axtree(self) -> str:
        last = ""
        for _ in range(3):
            try:
                text = build_axtree_text(self.page)
            except Exception as e:  # detached frame mid-navigation
                last = f"(accessibility tree unavailable: {e})"
                self.page.wait_for_timeout(800)
                continue
            # the tree's root carries the URL it was built from; if routing has not caught up, wait and retry
            m = re.search(r"url='([^']*)'", text[:400])
            if m and m.group(1) != self.page.url:
                self.page.wait_for_timeout(800)
                last = text
                continue
            return text
        return last

    def observe(self) -> dict:
        text = self.axtree()
        self.labels = {}
        for line in text.splitlines():
            m = LINE_RE.match(line)
            if m:
                self.labels[m.group(1)] = f"{m.group(2)} {m.group(3)}".strip()[:200]
        if len(text) > AXTREE_CHARS:
            text = text[:AXTREE_CHARS] + f"\n... [accessibility tree truncated: {len(text)} chars]"
        return {"url": self.page.url, "axtree": text, "screenshot": self.screenshot()}

    def screenshot(self) -> bytes:
        return self.page.screenshot(type="png", full_page=False, timeout=30_000)

    def label(self, ref: Optional[str]) -> str:
        return self.labels.get(str(ref), "") if ref else ""

    # -- actions ----------------------------------------------------------------------------------------------

    def run_batch(self, actions: list[dict], phase: str, guard=None) -> list[str]:
        """Run actions in order; stop at the first failure, block or URL change. Returns one result line each."""
        results = []
        for i, action in enumerate(actions):
            kind = action.get("kind")
            prev_url = self.page.url
            blocked = guard(action) if guard else None
            entry = {"phase": phase, "action": action, "label": self.label(action.get("ref")), "t": time.time(),
                     "url": prev_url, "step": self.step, "index": i + 1}
            if self.shot_dir is not None:
                entry.update(self._target(action, scroll=not blocked))
                entry["shot"] = self._shot(f"act_{self.step:03d}_{i + 1}.png")
            if blocked:
                entry["result"] = f"BLOCKED: {blocked}"
                self._record(entry)
                results.append(f"{i + 1}. {kind} BLOCKED: {blocked}")
                break
            try:
                detail = self._do(action)
                self.settle(prev_url)
                entry["result"] = "ok" + (f": {detail}" if detail else "")
                results.append(f"{i + 1}. {kind} {self._describe(action)} -> ok" + (f" ({detail})" if detail else ""))
            except Exception as e:
                entry["result"] = f"error: {str(e)[:300]}"
                self._record(entry)
                results.append(f"{i + 1}. {kind} {self._describe(action)} -> ERROR: {str(e)[:300]}")
                break
            self._record(entry)
            if self.page.url != prev_url:
                if i + 1 < len(actions):
                    results.append(f"(page changed to {self.page.url}; the remaining {len(actions) - i - 1} "
                                   "action(s) were not run)")
                break
        if self.shot_dir is not None and results:
            self._shot(f"act_{self.step:03d}_after.png")
        return results

    # -- interaction record (not shown to the model) ---------------------------------------------------------

    def _record(self, entry: dict):
        self.log.append(entry)
        if self.shot_dir is None:
            return
        try:
            with open(self.shot_dir / "actions.jsonl", "a") as f:
                f.write(json.dumps({**entry, "url_after": self.page.url}, default=str) + "\n")
        except Exception:
            pass

    def _shot(self, name: str) -> Optional[str]:
        try:
            (self.shot_dir / name).write_bytes(self.screenshot())
            return name
        except Exception:
            return None

    def _target(self, a: dict, scroll: bool) -> dict:
        """Where on the 1280x720 viewport the action lands: the element's box and the point Playwright clicks
        (its centre), or the raw point for coordinate / wheel actions. Scrolls the element into view first (as the
        click itself would) unless the action is blocked, so the box matches the act_ screenshot."""
        kind, page = a.get("kind"), self.page
        try:
            if a.get("ref") and kind in ("click", "fill", "press"):
                loc = page.locator(self._sel(a)).first
                if scroll:
                    try:
                        loc.scroll_into_view_if_needed(timeout=2_000)
                    except Exception:
                        pass
                b = loc.bounding_box(timeout=2_000)
                if not b:
                    return {"target": "element not rendered"}
                return {"box": [round(b["x"]), round(b["y"]), round(b["width"]), round(b["height"])],
                        "point": [round(b["x"] + b["width"] / 2), round(b["y"] + b["height"] / 2)]}
            if kind == "click_xy":
                return {"point": [min(max(int(float(a.get("x", 0))), 0), VIEWPORT[0] - 1),
                                  min(max(int(float(a.get("y", 0))), 0), VIEWPORT[1] - 1)]}
            if kind == "scroll":
                return {"point": [VIEWPORT[0] // 2, VIEWPORT[1] // 2],
                        "scroll_dy": 600 if str(a.get("direction", "down")) == "down" else -600}
            if kind in ("type_text", "press"):  # keyboard input goes to the focused element
                b = page.evaluate("() => { const e = document.activeElement; if (!e || e === document.body) "
                                  "return null; const r = e.getBoundingClientRect(); "
                                  "return {x: r.x, y: r.y, width: r.width, height: r.height}; }")
                if b:
                    return {"box": [round(b["x"]), round(b["y"]), round(b["width"]), round(b["height"])],
                            "target": "focused element"}
                return {"target": "no focused element"}
        except Exception as e:
            return {"target": f"not located: {str(e)[:120]}"}
        return {}

    def _describe(self, a: dict) -> str:
        if a.get("ref"):
            label = self.label(a["ref"])
            text = f" = {a['text']!r}" if a.get("kind") == "fill" else ""
            return f"[{a['ref']}]" + (f" {label}" if label else "") + text
        if a.get("kind") == "goto":
            return a.get("url", "")
        if a.get("kind") == "click_xy":
            return f"({a.get('x')}, {a.get('y')})"
        if a.get("kind") in ("type_text", "press"):
            return repr(a.get("text") or a.get("key"))
        if a.get("kind") == "scroll":
            return str(a.get("direction", "down"))
        return ""

    def _do(self, a: dict) -> Optional[str]:
        kind, page = a.get("kind"), self.page
        if kind not in KINDS:
            raise ActionError(f"unknown action kind {kind!r}; use one of {', '.join(KINDS)}")
        if kind == "click":
            sel = self._sel(a)
            loc = page.locator(sel).first
            try:
                loc.scroll_into_view_if_needed(timeout=ACTION_TIMEOUT_MS)
            except Exception:
                pass
            loc.click(timeout=ACTION_TIMEOUT_MS)
            return None
        if kind == "fill":
            sel = self._sel(a)
            text = str(a.get("text", ""))
            loc = page.locator(sel).first
            loc.fill(text, timeout=ACTION_TIMEOUT_MS)
            page.wait_for_timeout(150)
            try:
                value = loc.input_value(timeout=2_000)
            except Exception:
                return None
            return None if value == text else f"field now holds {value!r}"
        if kind == "press":
            key = str(a.get("key") or "Enter")
            if a.get("ref"):
                page.locator(self._sel(a)).first.press(key, timeout=ACTION_TIMEOUT_MS)
            else:
                page.keyboard.press(key)
            return None
        if kind == "type_text":
            page.keyboard.type(str(a.get("text", "")), delay=10)
            return None
        if kind == "goto":
            url = str(a.get("url", ""))
            if url.startswith("/"):
                url = self.origin + url
            if "{0.scheme}://{0.netloc}".format(urlparse(url)) != self.origin:
                raise ActionError(f"goto is limited to the portal ({self.origin})")
            page.goto(url, wait_until="networkidle", timeout=30_000)
            return None
        if kind == "back":
            page.go_back(wait_until="networkidle", timeout=30_000)
            return None
        if kind == "scroll":
            dy = 600 if str(a.get("direction", "down")) == "down" else -600
            page.mouse.move(VIEWPORT[0] // 2, VIEWPORT[1] // 2)
            page.mouse.wheel(0, dy)
            return None
        if kind == "click_xy":
            x = min(max(int(float(a.get("x", 0))), 0), VIEWPORT[0] - 1)
            y = min(max(int(float(a.get("y", 0))), 0), VIEWPORT[1] - 1)
            page.mouse.click(x, y)
            return None
        if kind == "wait":
            time.sleep(min(float(a.get("seconds", 1) or 1), 10))
            return None
        return None

    def _sel(self, a: dict) -> str:
        ref = str(a.get("ref") or "").strip().strip("[]")
        if not ref:
            raise ActionError(f"{a.get('kind')} needs an element id (ref)")
        return _element_selector(ref)
