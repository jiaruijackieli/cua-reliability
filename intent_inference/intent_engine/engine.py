"""Binary active-intent engine.

Maintains a posterior P(intent | answers so far) and, at each step, selects
the unasked yes/no question that maximizes expected information gain
(equivalently, the mutual information between the answer and the intent).
Greedy information-gain selection is the classic near-optimal strategy for
adaptive binary search under uncertainty ("noisy 20 questions").

Answer model:
    P(yes | intent, question) = eps + (1 - 2*eps) * truth[intent][attr]

where truth in [0,1] encodes how likely a user with that intent is to
truthfully say yes, and eps is the assumed answer-noise rate (mistakes,
ambiguity). An "unsure" answer applies no update.
"""

import math

YES, NO, UNSURE = "yes", "no", "unsure"


def entropy(dist):
    """Shannon entropy in bits of a probability dict {key: p}."""
    return -sum(p * math.log2(p) for p in dist.values() if p > 0.0)


class IntentEngine:
    def __init__(self, space, noise=0.08, prior=None):
        self.space = space
        self.noise = noise
        if prior is None:
            n = len(space)
            self.posterior = {name: 1.0 / n for name in space.intent_names}
        else:
            total = sum(prior.values())
            self.posterior = {k: v / total for k, v in prior.items()}
        self.asked = []          # [(attr, answer)]
        self._remaining = set(space.attribute_names)

    # probability model

    def p_yes_given_intent(self, intent, attr):
        t = self.space.truth[intent][attr]
        return self.noise + (1.0 - 2.0 * self.noise) * t

    def p_yes(self, attr, posterior=None):
        """Marginal probability the user answers yes to `attr` right now."""
        posterior = posterior or self.posterior
        return sum(
            p * self.p_yes_given_intent(intent, attr)
            for intent, p in posterior.items()
        )

    def _updated(self, posterior, attr, answer):
        """Posterior after observing `answer` to `attr` (does not mutate)."""
        if answer == UNSURE:
            return dict(posterior)
        new = {}
        for intent, p in posterior.items():
            py = self.p_yes_given_intent(intent, attr)
            new[intent] = p * (py if answer == YES else 1.0 - py)
        total = sum(new.values())
        if total == 0.0:  # numerically impossible evidence; keep old posterior
            return dict(posterior)
        return {k: v / total for k, v in new.items()}

    # question selection

    def information_gain(self, attr):
        """Expected reduction in posterior entropy from asking `attr`."""
        py = self.p_yes(attr)
        h_now = entropy(self.posterior)
        h_yes = entropy(self._updated(self.posterior, attr, YES))
        h_no = entropy(self._updated(self.posterior, attr, NO))
        return h_now - (py * h_yes + (1.0 - py) * h_no)

    def best_question(self):
        """Unasked attribute with maximum expected information gain."""
        if not self._remaining:
            return None
        return max(self._remaining, key=self.information_gain)

    # public stepping API

    def observe(self, attr, answer):
        if answer not in (YES, NO, UNSURE):
            raise ValueError(f"answer must be yes/no/unsure, got {answer!r}")
        self.posterior = self._updated(self.posterior, attr, answer)
        self.asked.append((attr, answer))
        self._remaining.discard(attr)

    def top(self, k=3):
        ranked = sorted(self.posterior.items(), key=lambda kv: -kv[1])
        return ranked[:k]

    def confidence(self):
        return max(self.posterior.values())

    def guess(self):
        return max(self.posterior, key=self.posterior.get)
