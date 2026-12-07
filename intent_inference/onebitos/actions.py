"""Action primitives (spec D) with risk levels (spec G) and post-action
verification (spec F).

Every action declares:
  * risk   — READ < DRAFT < SHARE < DESTRUCTIVE (see safety.py for gating)
  * execute(dry_run) — perform the OS-level step (macOS `open`, mailto:, …)
  * verify() — best-effort check that the expected change occurred
    (process now running, file exists, …); None = unverifiable.

Design rules:
  * SHARE-level effects (actually sending email/messages) are NOT implemented
    as automation: compose_email builds a mailto: DRAFT in the user's mail
    client and the human presses Send. The agent's ceiling is DRAFT.
  * DESTRUCTIVE actions (delete, purchase) have no executor at all — the
    safety gate denies them and the registry cannot express them.
  * Action parameters are structured fields from collectors or user answers;
    free text (window titles, web content) is never parsed into parameters.
"""

import subprocess
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

from .safety import Risk


def _processes():
    try:
        return subprocess.run(["ps", "-axo", "comm"], capture_output=True,
                              text=True, timeout=5).stdout.lower()
    except Exception:
        return ""


@dataclass
class Action:
    kind: str
    description: str
    risk: Risk
    params: dict = field(default_factory=dict)
    executed: bool = False
    ok: bool | None = None

    def execute(self, dry_run=False):
        self.executed = True
        if dry_run:
            self.ok = True
            return True
        try:
            self.ok = _EXECUTORS[self.kind](self.params)
        except Exception:
            self.ok = False
        return self.ok

    def verify(self):
        """True/False if checkable, None if this action is unverifiable."""
        checker = _VERIFIERS.get(self.kind)
        if checker is None:
            return None
        try:
            return checker(self.params)
        except Exception:
            return False

    def execute_verified(self, dry_run=False, retries=1):
        """Execute, verify, retry once on failure (spec F recovery loop).

        Returns (success, note)."""
        for attempt in range(retries + 1):
            if not self.execute(dry_run=dry_run):
                if attempt < retries:
                    time.sleep(0.5)
                    continue
                return False, f"{self.kind}: execution failed"
            if dry_run:
                return True, f"{self.kind}: dry run"
            time.sleep(0.6)  # give the OS a beat before checking
            v = self.verify()
            if v is not False:
                note = "verified" if v else "done (unverifiable)"
                return True, f"{self.kind}: {note}"
            if attempt < retries:
                time.sleep(0.5)
        return False, f"{self.kind}: executed but verification failed"


# executors

def _open_app(p):
    return subprocess.run(["open", "-a", p["app"]], capture_output=True,
                          timeout=10).returncode == 0


def _open_url(p):
    return subprocess.run(["open", p["url"]], capture_output=True,
                          timeout=10).returncode == 0


def _open_file(p):
    if not Path(p["path"]).exists():
        return False
    return subprocess.run(["open", p["path"]], capture_output=True,
                          timeout=10).returncode == 0


def _reveal_file(p):
    if not Path(p["path"]).exists():
        return False
    return subprocess.run(["open", "-R", p["path"]], capture_output=True,
                          timeout=10).returncode == 0


def _web_search(p):
    q = urllib.parse.quote_plus(p["query"])
    return _open_url({"url": f"https://duckduckgo.com/?q={q}"})


def _compose_email(p):
    """Open a DRAFT in the default mail client. Never sends."""
    query = urllib.parse.urlencode(
        {k: p[k] for k in ("subject", "body") if p.get(k)},
        quote_via=urllib.parse.quote)
    addr = urllib.parse.quote(p.get("to", ""))
    return _open_url({"url": f"mailto:{addr}?{query}" if query
                      else f"mailto:{addr}"})


_EXECUTORS = {
    "open_app": _open_app,
    "open_url": _open_url,
    "open_file": _open_file,
    "reveal_file": _reveal_file,
    "web_search": _web_search,
    "compose_email": _compose_email,
}

# verifiers (spec F)

def _verify_app_running(p):
    return p["app"].lower() in _processes()


def _verify_file_exists(p):
    return Path(p["path"]).exists()


_VERIFIERS = {
    "open_app": _verify_app_running,
    "open_file": _verify_file_exists,
    "reveal_file": _verify_file_exists,
    # open_url / web_search / compose_email hand off to the default browser
    # or mail client; there is no reliable signal to check -> unverifiable.
}


# convenience constructors

def open_app(app):
    return Action("open_app", f"open {app}", Risk.READ, {"app": app})


def open_file(path):
    return Action("open_file", f"open {Path(path).name}", Risk.READ,
                  {"path": str(path)})


def web_search(query):
    return Action("web_search", f"web-search “{query}”", Risk.READ,
                  {"query": query})


def open_url(url, label=None):
    return Action("open_url", label or f"open {url}", Risk.READ, {"url": url})


def compose_email(to="", subject="", body=""):
    who = to or "(recipient to be chosen)"
    return Action("compose_email", f"draft an email to {who}", Risk.DRAFT,
                  {"to": to, "subject": subject, "body": body})
