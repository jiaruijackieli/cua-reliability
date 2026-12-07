"""Agent-facing browser tools and their translation to BrowserGym actions.

Each tool is a strict JSON-schema tool for the model and compiles to one
BrowserGym high-level action string (e.g. `click('a12')`). Tools are split into
observation tools (`read_only=True`: they can navigate and look but never change
anything, which the adapter enforces at the network layer) and action tools.

`follow_link` and `reload` are EGA additions: they let an agent navigate during
reconstruction, when clicking is not allowed because a click might submit a form.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ega.types import ToolSpec

BID = {"type": "string", "description": "element id, the bracketed value in the page, e.g. 'a12'"}


def _obj(**props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


class NotALink(ValueError):
    pass


@dataclass(frozen=True)
class BrowserTool:
    name: str
    description: str
    schema: dict[str, Any]
    subset: str | None  # BrowserGym action subset that provides it (None = always available)
    read_only: bool
    # (tool input, resolver) -> BrowserGym action string. The resolver answers
    # page questions some tools need: resolver("href", bid) or resolver("url").
    compile: Callable[[dict[str, Any], Callable[..., str]], str]

    def spec(self) -> ToolSpec:
        prefix = "Observation tool (changes nothing). " if self.read_only else ""
        return ToolSpec(self.name, prefix + self.description, self.schema, read_only=self.read_only)


def _call(fn: str, *args: Any) -> str:
    return f"{fn}({', '.join(repr(a) for a in args)})"


TOOLS: list[BrowserTool] = [
    # observation tools
    BrowserTool("read_page", "Show the current page again.", _obj(), None, True,
                lambda a, r: _call("noop", 0)),
    BrowserTool("follow_link", "Open the link with this element id (navigates; never submits forms).",
                _obj(bid=BID), "nav", True, lambda a, r: _call("goto", r("href", a["bid"]))),
    BrowserTool("reload", "Reload the current page from the server to see its latest state.",
                _obj(), "nav", True, lambda a, r: _call("goto", r("url"))),
    BrowserTool("goto", "Navigate to a URL.", _obj(url={"type": "string"}), "nav", True,
                lambda a, r: _call("goto", a["url"])),
    BrowserTool("go_back", "Go back in the browser history.", _obj(), "nav", True,
                lambda a, r: _call("go_back")),
    BrowserTool("go_forward", "Go forward in the browser history.", _obj(), "nav", True,
                lambda a, r: _call("go_forward")),
    BrowserTool("scroll", "Scroll the page by a number of pixels (positive delta_y scrolls down).",
                _obj(delta_x={"type": "number"}, delta_y={"type": "number"}), "bid", True,
                lambda a, r: _call("scroll", a["delta_x"], a["delta_y"])),
    BrowserTool("hover", "Move the mouse over an element.", _obj(bid=BID), "bid", True,
                lambda a, r: _call("hover", a["bid"])),
    BrowserTool("tab_focus", "Switch to the browser tab with this 0-based index.",
                _obj(index={"type": "integer"}), "tab", True, lambda a, r: _call("tab_focus", a["index"])),
    # action tools
    BrowserTool("click", "Click an element (buttons, links, checkboxes, ...).", _obj(bid=BID), "bid", False,
                lambda a, r: _call("click", a["bid"])),
    BrowserTool("fill", "Replace the contents of a text field with `value`.",
                _obj(bid=BID, value={"type": "string"}), "bid", False,
                lambda a, r: _call("fill", a["bid"], a["value"])),
    BrowserTool("select_option", "Select one or more options in a <select> element, by label or value.",
                _obj(bid=BID, options={"type": "array", "items": {"type": "string"}}), "bid", False,
                lambda a, r: _call("select_option", a["bid"], a["options"])),
    BrowserTool("press", "Focus an element and press a key combination, e.g. 'Enter' or 'ControlOrMeta+a'.",
                _obj(bid=BID, key_comb={"type": "string"}), "bid", False,
                lambda a, r: _call("press", a["bid"], a["key_comb"])),
    BrowserTool("clear", "Clear a text field.", _obj(bid=BID), "bid", False,
                lambda a, r: _call("clear", a["bid"])),
    BrowserTool("new_tab", "Open a new browser tab.", _obj(), "tab", False, lambda a, r: _call("new_tab")),
    BrowserTool("tab_close", "Close the current browser tab.", _obj(), "tab", False,
                lambda a, r: _call("tab_close")),
    BrowserTool("send_msg_to_user", "Send a message to the user. When the task asks a question, "
                "this is how you give the answer; it may end the episode.",
                _obj(text={"type": "string"}), "chat", False, lambda a, r: _call("send_msg_to_user", a["text"])),
    BrowserTool("report_infeasible", "Tell the user the task cannot be done, and why. Ends the episode.",
                _obj(reason={"type": "string"}), "infeas", False,
                lambda a, r: _call("report_infeasible", a["reason"])),
]

BY_NAME = {t.name: t for t in TOOLS}


def tools_for(subsets: tuple[str, ...]) -> list[BrowserTool]:
    return [t for t in TOOLS if t.subset is None or t.subset in subsets]
