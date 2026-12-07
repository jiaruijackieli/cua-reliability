"""Task-hypothesis generation (spec B): turn a context snapshot into a
dynamic space of concrete, *actionable* task hypotheses, each carrying

  * attrs — likelihoods for the yes/no question bank (intent_engine format)
  * plan  — the parameterized action sequence that accomplishes the task
  * prior_weight — context-driven boost (log-linear, like the context prior)

The hypothesis space is rebuilt every session, so hypotheses can be
parameterized by *this* context: "email <attendee> about <event>" exists
only when the calendar shows such an event.

A null hypothesis ("something else") with uninformative attributes absorbs
probability when no concrete hypothesis fits — the agent then degrades to
asking, and finally to giving up gracefully, instead of acting on a bad MAP.

Injection stance: hypothesis names/plans embed collected strings (file
names, event titles, contact addresses) as INERT display/param text taken
from structured collector fields only. Free text is never parsed for
commands, and window titles never reach action parameters.
"""

from dataclasses import dataclass, field
from pathlib import Path

from intent_engine.space import IntentSpace

from . import actions as act

QUESTIONS = {
    "communicate": "Is this task about communicating with someone?",
    "cal_related": "Is it connected to an upcoming calendar event?",
    "current_screen": "Is it about what's currently on your screen?",
    "recent_doc": "Is it about a file you worked on recently?",
    "lookup": "Are you trying to find or look something up?",
    "media": "Is it about playing music or other media?",
    "create_text": "Will it involve writing some text?",
    "urgent": "Does it need to happen in the next few minutes?",
    "email_medium": "Would this happen over email?",
}


@dataclass
class Hypothesis:
    name: str
    attrs: dict
    plan: list
    prior_weight: float = 1.0
    contact: str | None = None   # structured param, recorded for learning
    kind: str = ""               # stable id for history statistics
    null: bool = False

    def plan_summary(self):
        return "; ".join(a.description for a in self.plan) or "(nothing)"


def _mail_app(ctx):
    return "Mail"  # default macOS client; mailto: respects the user default


def generate(ctx, history_sessions=None):
    """Context snapshot -> list of Hypothesis."""
    hyps = []
    apps = set(ctx.get("app_categories", []))
    events = ctx.get("events", [])
    front = (ctx.get("frontmost_app") or "").lower()

    # email / communication
    mail_front = any(k in front for k in ("mail", "outlook", "spark"))
    hyps.append(Hypothesis(
        name="reply to the email on your screen",
        kind="reply_current_email",
        attrs={"communicate": 1, "current_screen": 1, "email_medium": 1,
               "create_text": 1, "urgent": 0.4},
        plan=[act.open_app(_mail_app(ctx)),
              act.compose_email(subject="Re: (current message)")],
        prior_weight=4.0 if mail_front else (1.2 if "mail" in apps else 0.4),
    ))
    hyps.append(Hypothesis(
        name="check your new email",
        kind="check_email",
        attrs={"communicate": 0.4, "email_medium": 1, "lookup": 0.5,
               "current_screen": 0.3},
        plan=[act.open_app(_mail_app(ctx))],
        prior_weight=1.4 if "mail" in apps else 1.0,
    ))

    for ev in events[:2]:
        start = ev["start"].strftime("%H:%M")
        soon = 0 <= (ev["start"] - ctx["now"]).total_seconds() <= 3600
        for attendee in ev["attendees"][:3]:
            hyps.append(Hypothesis(
                name=f"email {attendee} about “{ev['title']}” ({start})",
                kind="email_attendee",
                attrs={"communicate": 1, "cal_related": 1, "email_medium": 1,
                       "create_text": 1, "urgent": 0.6 if soon else 0.3},
                plan=[act.open_app(_mail_app(ctx)),
                      act.compose_email(to=attendee, subject=ev["title"])],
                prior_weight=2.0 if soon else 1.3,
                contact=attendee,
            ))
            if soon:
                hyps.append(Hypothesis(
                    name=f"tell {attendee} you're running late to "
                         f"“{ev['title']}”",
                    kind="running_late",
                    attrs={"communicate": 1, "cal_related": 1, "urgent": 1,
                           "email_medium": 0.7, "create_text": 0.6},
                    plan=[act.open_app(_mail_app(ctx)),
                          act.compose_email(
                              to=attendee,
                              subject=f"Running late — {ev['title']}",
                              body="I'm running a few minutes late — "
                                   "be there as soon as I can.")],
                    prior_weight=2.2,
                    contact=attendee,
                ))

    # calendar
    hyps.append(Hypothesis(
        name="look at your calendar",
        kind="open_calendar",
        attrs={"cal_related": 1, "lookup": 0.7, "communicate": 0.1},
        plan=[act.open_app("Calendar")],
        prior_weight=1.6 if events else 0.9,
    ))

    # documents / files
    for path in ctx.get("recent_files", [])[:3]:
        hyps.append(Hypothesis(
            name=f"open the recent file “{Path(path).name}”",
            kind="open_recent_file",
            attrs={"recent_doc": 1, "create_text": 0.5, "lookup": 0.3,
                   "current_screen": 0.2},
            plan=[act.open_file(path)],
            prior_weight=1.2,
        ))

    # web search
    hyps.append(Hypothesis(
        name="search the web for something",
        kind="web_search",
        attrs={"lookup": 1, "communicate": 0.05, "create_text": 0.2},
        plan=[act.web_search("")],  # query filled in at execution time
        prior_weight=1.5 if "browser" in apps else 1.0,
    ))

    # media
    music_app = "Spotify" if "media" in apps and _spotify_installed() else "Music"
    hyps.append(Hypothesis(
        name=f"play music ({music_app})",
        kind="play_music",
        attrs={"media": 1, "lookup": 0.1},
        plan=[act.open_app(music_app)],
        prior_weight=1.4 if "media" in apps else 1.0,
    ))

    # null hypothesis
    hyps.append(Hypothesis(
        name="something else I can't do yet",
        kind="other",
        attrs={q: 0.5 for q in QUESTIONS},
        plan=[],
        prior_weight=1.0,
        null=True,
    ))

    _apply_history_boost(hyps, history_sessions or [])
    return hyps


def _spotify_installed():
    return Path("/Applications/Spotify.app").exists()


def _apply_history_boost(hyps, sessions, strength=8.0):
    """Personalization (spec H): boost hypothesis kinds and contacts the
    user has confirmed before. Laplace-smoothed frequency lift, shrunk by
    `strength` pseudo-sessions."""
    n = len(sessions)
    if n == 0:
        return
    kind_counts, contact_counts = {}, {}
    for s in sessions:
        kind_counts[s.get("kind")] = kind_counts.get(s.get("kind"), 0) + 1
        if s.get("contact"):
            contact_counts[s["contact"]] = contact_counts.get(s["contact"], 0) + 1
    k = max(len(kind_counts), 1)
    for h in hyps:
        if h.null:
            continue
        freq = (kind_counts.get(h.kind, 0) + 1) / (n + k)
        lift = freq * k  # 1.0 when uniform across kinds
        w = n / (n + strength)
        h.prior_weight *= lift ** w
        if h.contact and contact_counts:
            cfreq = contact_counts.get(h.contact, 0) / n
            h.prior_weight *= 1.0 + cfreq  # frequent contacts up to 2x


def build_space(hyps):
    """Hypotheses -> (IntentSpace, prior dict) for the question engine."""
    intents = {h.name: h.attrs for h in hyps}
    space = IntentSpace(QUESTIONS, intents)
    total = sum(h.prior_weight for h in hyps)
    prior = {h.name: h.prior_weight / total for h in hyps}
    return space, prior
