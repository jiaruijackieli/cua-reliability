"""Contextual prior: fuse hand-crafted knowledge with learned history.

Log-linear (product-of-experts) model over context tokens t:

    pi(m | c)  proportional to  base(m) * PROD_{t in c} lift(t, m)

where lift(t, m) estimates the likelihood ratio P(t | m) / P(t).

Each lift geometrically blends a hand-crafted value H (data/context_model.json)
with a learned value L (Laplace-smoothed lift from recorded sessions in
data/history.json):

    lift = H^(1-w) * L^w,   w = n(m) / (n(m) + s)

so with no history the prior follows the hand-crafted model, and as sessions
for intent m accumulate, the data takes over (shrinkage estimator with
pseudo-count strength s). base(m) likewise blends uniform with the intent's
historical frequency.

Why this helps, in the project's own theory: the converse bound says
E[#questions] >= H(prior) / C(eps). Context lowers the prior's entropy, so
every bit of context is worth about 1/C(eps) questions (~1.7 at eps = 8%).
"""

import json
import math
import time
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MODEL_PATH = DATA_DIR / "context_model.json"
HISTORY_PATH = DATA_DIR / "history.json"

LIFT_CAP = 10.0  # clamp lifts to [1/LIFT_CAP, LIFT_CAP] for stability


class ContextPrior:
    def __init__(self, space, model_path=MODEL_PATH, history_path=HISTORY_PATH,
                 shrinkage=10.0, base_pseudo=5.0):
        self.space = space
        self.history_path = Path(history_path)
        self.shrinkage = shrinkage
        self.base_pseudo = base_pseudo

        self.handcrafted = {}
        if model_path and Path(model_path).exists():
            with open(model_path) as f:
                self.handcrafted = json.load(f).get("lifts", {})

        self.sessions = []
        if self.history_path.exists():
            with open(self.history_path) as f:
                self.sessions = json.load(f).get("sessions", [])

        self._recount()

    # history

    def _recount(self):
        self.n_total = len(self.sessions)
        self.n_intent = {m: 0 for m in self.space.intent_names}
        self.n_token = {}
        self.n_token_intent = {}
        for s in self.sessions:
            m = s["intent"]
            if m not in self.n_intent:
                continue  # intent removed from the space since recording
            self.n_intent[m] += 1
            for t in s["tokens"]:
                self.n_token[t] = self.n_token.get(t, 0) + 1
                key = (t, m)
                self.n_token_intent[key] = self.n_token_intent.get(key, 0) + 1

    def record(self, tokens, intent, qa=None):
        """Append one confirmed session to history and update counts.

        qa: optional [(question_attr, answer), ...] from the session, used
        later to estimate the user's personal answer-noise rates."""
        session = {"time": time.time(), "tokens": sorted(tokens),
                   "intent": intent, "qa": [list(x) for x in (qa or [])]}
        self.sessions.append(session)
        self._recount()
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.history_path, "w") as f:
            json.dump({"sessions": self.sessions}, f, indent=1)

    # lift estimation

    def _learned_lift(self, token, intent):
        """Laplace-smoothed estimate of P(token | intent) / P(token)."""
        a = 1.0
        p_t_m = ((self.n_token_intent.get((token, intent), 0) + a)
                 / (self.n_intent[intent] + 2 * a))
        p_t = (self.n_token.get(token, 0) + a) / (self.n_total + 2 * a)
        return p_t_m / p_t

    def lift(self, token, intent):
        h = self.handcrafted.get(token, {}).get(intent, 1.0)
        n_m = self.n_intent[intent]
        if n_m == 0:
            blended = h
        else:
            w = n_m / (n_m + self.shrinkage)
            blended = math.exp((1 - w) * math.log(h)
                               + w * math.log(self._learned_lift(token, intent)))
        return min(max(blended, 1.0 / LIFT_CAP), LIFT_CAP)

    # the prior

    def compute(self, tokens):
        """Prior over intents given context tokens. Returns (prior, info)."""
        m_count = len(self.space)
        uniform = 1.0 / m_count
        prior = {}
        for m in self.space.intent_names:
            base = ((self.n_intent[m] + self.base_pseudo)
                    / (self.n_total + self.base_pseudo * m_count))
            log_p = math.log(base)
            for t in tokens:
                log_p += math.log(self.lift(t, m))
            prior[m] = math.exp(log_p)
        total = sum(prior.values())
        prior = {m: p / total for m, p in prior.items()}

        h_uniform = math.log2(m_count)
        h_prior = -sum(p * math.log2(p) for p in prior.values() if p > 0)
        info = {
            "bits_gained": h_uniform - h_prior,
            "prior_entropy": h_prior,
            "history_sessions": self.n_total,
        }
        return prior, info
