"""Personalization (spec H): learn the user's answer-noise rates, common
tasks/contacts, and response speed from confirmed session history.

History lives in data/agent_history.json:
  {"sessions": [{"time": ..., "tokens": [...], "kind": "email_attendee",
                 "contact": "...", "qa": [["communicate", "yes"], ...],
                 "avg_answer_seconds": 2.1}]}

Noise estimation: each recorded (question, answer) pair is compared with the
confirmed hypothesis's truth value for that question. Unambiguous questions
(truth >= 0.75 or <= 0.25) become Bernoulli trials for the user's false-yes
and false-no rates; Beta(2, 23) smoothing (mean 0.08) keeps early estimates
near the default. The engine's asymmetric channel then uses
P(yes|T) = fp + (1 - fp - fn) * T, which sharpens the posterior update
exactly where this user is reliable.
"""

import json
import time
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
HISTORY_PATH = DATA_DIR / "agent_history.json"

BETA_A, BETA_B = 2.0, 23.0  # prior pseudo-counts: mean 0.08


class Personalization:
    def __init__(self, space_lookup=None, history_path=HISTORY_PATH):
        self.history_path = Path(history_path) if history_path else None
        self.sessions = []
        if self.history_path and self.history_path.exists():
            try:
                with open(self.history_path) as f:
                    self.sessions = json.load(f).get("sessions", [])
            except (OSError, json.JSONDecodeError):
                self.sessions = []

    def record(self, tokens, hypothesis, qa, answer_seconds=None):
        session = {
            "time": time.time(),
            "tokens": sorted(tokens),
            "kind": hypothesis.kind,
            "contact": hypothesis.contact,
            "qa": [list(x) for x in qa],
            "avg_answer_seconds": answer_seconds,
        }
        self.sessions.append(session)
        if self.history_path:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_path, "w") as f:
                json.dump({"sessions": self.sessions}, f, indent=1)

    # learned quantities

    def noise_rates(self, truth_of):
        """(false_yes, false_no) from history.

        truth_of(kind, question) -> truth value in [0,1] or None if that
        question no longer exists for that hypothesis kind."""
        fy_k = fy_n = fn_k = fn_n = 0
        for s in self.sessions:
            for question, answer in s.get("qa", []):
                t = truth_of(s.get("kind"), question)
                if t is None or answer not in ("yes", "no"):
                    continue
                if t <= 0.25:      # a truthful user answers "no"
                    fy_n += 1
                    fy_k += answer == "yes"
                elif t >= 0.75:    # a truthful user answers "yes"
                    fn_n += 1
                    fn_k += answer == "no"
        fp = (fy_k + BETA_A) / (fy_n + BETA_A + BETA_B)
        fn = (fn_k + BETA_A) / (fn_n + BETA_A + BETA_B)
        return fp, fn

    def question_budget(self, base=8):
        """Fast answerers tolerate more questions, slow ones fewer."""
        times = [s["avg_answer_seconds"] for s in self.sessions
                 if s.get("avg_answer_seconds")]
        if len(times) < 3:
            return base
        avg = sum(times) / len(times)
        if avg <= 2.0:
            return base + 3
        if avg >= 6.0:
            return max(4, base - 3)
        return base
