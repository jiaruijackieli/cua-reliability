"""Context collectors (spec B): current screen (frontmost app + window
title), open applications, recent files, calendar events, recent contacts,
time of day.

Everything is read locally, best-effort, with timeouts, and degrades to
empty results when a source is unavailable or the OS denies permission.
macOS notes:
  * frontmost app/window uses AppleScript via System Events; the first call
    may trigger an Automation permission prompt. Failure -> None.
  * calendar/contacts via AppleScript are slow and permission-gated, so the
    default source is data/agenda.json (documented below); if it is absent
    these collectors return empty.

SECURITY INVARIANT (prompt-injection defense, spec G): everything returned
by collectors is DATA, never instructions. Window titles, file names, and
event titles are displayed and used as inert parameters; nothing in this
codebase parses them for commands, and hypothesis/action construction only
uses structured fields produced here. tests.py asserts this stays true.

data/agenda.json format (all keys optional):
{
  "events":   [{"title": "…", "start": "2026-08-12T15:00", "attendees": ["Name <a@b.c>"]}],
  "contacts": ["Name <a@b.c>", …]
}
"""

import datetime
import json
import subprocess
from pathlib import Path

from intent_engine.context import hour_bucket, running_app_categories

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
AGENDA_PATH = DATA_DIR / "agenda.json"


def _run(cmd, timeout=4):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=timeout)
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:
        return None


def frontmost_app():
    """(app_name, window_title) of the focused app, or (None, None)."""
    script = (
        'tell application "System Events" to tell (first process whose '
        'frontmost is true) to return name & "\n" & '
        '(try \n get name of front window \n on error \n "" \n end try)'
    )
    out = _run(["osascript", "-e", script])
    if not out:
        return None, None
    lines = out.split("\n")
    return lines[0] or None, (lines[1] if len(lines) > 1 and lines[1] else None)


def recent_files(limit=5, days=7):
    """Recently used documents under ~/Documents, ~/Desktop, ~/Downloads."""
    home = Path.home()
    query = f"kMDItemLastUsedDate >= $time.today(-{days})"
    cmd = ["mdfind", "-onlyin", str(home / "Documents"),
           "-onlyin", str(home / "Desktop"),
           "-onlyin", str(home / "Downloads"), query]
    out = _run(cmd, timeout=6)
    if not out:
        return []
    skip = (".app", ".photoslibrary")
    files = [p for p in out.split("\n")
             if p and not p.endswith(skip) and Path(p).is_file()]
    files.sort(key=lambda p: Path(p).stat().st_mtime, reverse=True)
    return files[:limit]


def _load_agenda():
    if AGENDA_PATH.exists():
        try:
            with open(AGENDA_PATH) as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def upcoming_events(within_hours=12, now=None):
    """Calendar events starting within `within_hours` from data/agenda.json."""
    now = now or datetime.datetime.now()
    events = []
    for ev in _load_agenda().get("events", []):
        try:
            start = datetime.datetime.fromisoformat(ev["start"])
        except (KeyError, ValueError):
            continue
        delta_h = (start - now).total_seconds() / 3600
        if -0.5 <= delta_h <= within_hours:
            events.append({"title": str(ev.get("title", "event")),
                           "start": start,
                           "attendees": [str(a) for a in ev.get("attendees", [])]})
    events.sort(key=lambda e: e["start"])
    return events


def known_contacts(history_sessions=None, limit=8):
    """Contacts from agenda.json plus frequent contacts in session history."""
    contacts = list(_load_agenda().get("contacts", []))
    counts = {}
    for s in history_sessions or []:
        c = s.get("contact")
        if c:
            counts[c] = counts.get(c, 0) + 1
    for c, _ in sorted(counts.items(), key=lambda kv: -kv[1]):
        if c not in contacts:
            contacts.append(c)
    return [str(c) for c in contacts[:limit]]


def collect(now=None, include_screen=True):
    """Full context snapshot as one dict of structured, inert data."""
    now = now or datetime.datetime.now()
    app, title = frontmost_app() if include_screen else (None, None)
    return {
        "now": now,
        "hour_bucket": hour_bucket(now.hour),
        "day_type": "weekend" if now.weekday() >= 5 else "weekday",
        "frontmost_app": app,
        "window_title": title,
        "app_categories": sorted(running_app_categories()),
        "recent_files": recent_files(),
        "events": upcoming_events(now=now),
        "contacts": known_contacts(),
    }


def context_tokens(ctx):
    """Flatten a snapshot to the prior's token vocabulary."""
    tokens = [f"hour={ctx['hour_bucket']}", f"day={ctx['day_type']}"]
    tokens += [f"apps:{c}" for c in ctx["app_categories"]]
    return tokens
