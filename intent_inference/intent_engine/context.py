"""Local machine-context collection for the contextual prior.

Everything is read locally and stays local: the system clock and the list
of running applications (via `ps`, no special permissions). Context is
encoded as a flat list of string tokens, e.g.:

    ["hour=morning", "day=weekday", "apps:browser", "apps:ide"]

Tokens are the keys shared by the hand-crafted model (data/context_model.json),
the session history (data/history.json), and the prior computation.
"""

import datetime
import subprocess

# category -> substrings matched (case-insensitive) against running-process paths
APP_CATEGORIES = {
    "ide": ["visual studio code", "xcode", "intellij", "pycharm", "webstorm",
            "cursor", "sublime text", "android studio", "zed.app"],
    "terminal": ["terminal.app", "iterm", "warp.app", "alacritty", "kitty",
                 "ghostty"],
    "browser": ["google chrome", "safari.app", "firefox", "arc.app",
                "microsoft edge", "brave browser"],
    "mail": ["mail.app", "outlook", "spark", "mimestream", "thunderbird"],
    "chat": ["slack", "discord", "messages.app", "telegram", "whatsapp",
             "signal", "wechat"],
    "meeting": ["zoom.us", "microsoft teams", "webex", "facetime"],
    "media": ["spotify", "music.app", "vlc", "iina", "tv.app", "podcasts.app"],
    "office": ["microsoft word", "microsoft excel", "microsoft powerpoint",
               "pages.app", "numbers.app", "keynote", "notion", "obsidian"],
    "game": ["steam", "epic games", "battle.net", "minecraft", "riotclient"],
    "design": ["photoshop", "illustrator", "figma", "sketch.app", "affinity",
               "final cut", "premiere", "davinci resolve", "blender",
               "gimp", "krita", "procreate"],
}


def hour_bucket(hour):
    if 5 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 16:
        return "afternoon"
    if 17 <= hour <= 21:
        return "evening"
    return "night"


def running_app_categories():
    """Categories of currently running user applications (best effort)."""
    try:
        out = subprocess.run(
            ["ps", "-axo", "comm"], capture_output=True, text=True, timeout=5
        ).stdout.lower()
    except Exception:
        return set()
    return {
        cat for cat, needles in APP_CATEGORIES.items()
        if any(n in out for n in needles)
    }


def collect_context(now=None, include_apps=True):
    """Returns (tokens, human-readable summary string)."""
    now = now or datetime.datetime.now()
    tokens = [
        f"hour={hour_bucket(now.hour)}",
        f"day={'weekend' if now.weekday() >= 5 else 'weekday'}",
    ]
    parts = [hour_bucket(now.hour),
             "weekend" if now.weekday() >= 5 else "weekday"]
    if include_apps:
        cats = sorted(running_app_categories())
        tokens += [f"apps:{c}" for c in cats]
        if cats:
            parts.append("apps: " + ", ".join(cats))
    return tokens, " | ".join(parts)
