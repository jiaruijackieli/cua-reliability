"""ARIA: Annealed-Renyi Intent Acquisition.

A second-generation binary active-intent engine. Three ideas beyond greedy
Shannon information gain:

1.  Renyi-alpha objective family.
    H_a(p) = (1/(1-a)) * log2( sum_i p_i^a )  unifies the classic objectives:
      a -> 1   Shannon entropy      (greedy InfoMax / generalized binary search)
      a  = 2   collision entropy    (equivalent to EC^2 pair-cutting / Gini)
      a -> inf min-entropy -log2(max p)  (directly the MAP identification goal)

2.  Confidence-annealed order:  alpha(p) = 1 + odds(MAP) = 1 + pmax/(1-pmax),
    clipped to [1, alpha_max]. Near-uniform posteriors give alpha ~ 1
    (explore: maximize expected Shannon information), while a confident
    posterior drives alpha -> inf (exploit: ask the question that maximally
    confirms or refutes the leading hypothesis). The selection objective
    thereby anneals smoothly into the decision objective.

3.  Non-myopic lookahead. Greedy question selection is provably suboptimal
    under noise; ARIA scores the top-B candidates by depth-d expectimax
    (branching on yes/no with their marginal probabilities), which recovers
    most of the non-myopic value at O((2B)^(d-1) * Q * M) cost.

Everything is vectorized with numpy: one selection step is a handful of
matrix operations, so the engine scales to thousands of intents.

Answer model (binary symmetric channel): with noise rate eps,
    P(yes | intent m, question q) = eps + (1 - 2*eps) * truth[m][q].
The BSC capacity C(eps) = 1 - h2(eps) yields the converse lower bound
    E[#questions] >= H(prior) / C(eps)
which benchmark.py reports as an efficiency ceiling.
"""

import math

import numpy as np

YES, NO, UNSURE = "yes", "no", "unsure"

_TINY = 1e-300


def h2(eps):
    """Binary entropy function in bits."""
    if eps <= 0.0 or eps >= 1.0:
        return 0.0
    return -eps * math.log2(eps) - (1 - eps) * math.log2(1 - eps)


def bsc_capacity(eps):
    """Capacity in bits/question of the noisy yes/no answer channel."""
    return 1.0 - h2(eps)


def renyi_entropy_cols(P, alpha):
    """Renyi entropy (bits) of each column of P (columns are distributions)."""
    if abs(alpha - 1.0) < 1e-9:  # Shannon limit (L'Hopital of the general form)
        with np.errstate(divide="ignore", invalid="ignore"):
            X = np.where(P > 0.0, P * np.log2(np.maximum(P, _TINY)), 0.0)
        return -X.sum(axis=0)
    s = np.maximum(np.power(P, alpha).sum(axis=0), _TINY)
    return np.log2(s) / (1.0 - alpha)


class AriaEngine:
    """Active binary questioner over a fixed intent space.

    policy:
      "aria"     annealed alpha + depth-`depth` beam lookahead  (default)
      "aria-1"   annealed alpha, myopic (depth 1)
      "shannon"  fixed alpha=1, myopic  (the v1 greedy InfoMax baseline)
      "gini"     fixed alpha=2, myopic  (EC^2 / pair-cutting style)
    """

    def __init__(self, space, noise=0.08, prior=None, policy="aria",
                 alpha_max=64.0, beam=6, depth=2):
        self.space = space
        self.intent_names = list(space.intent_names)
        self.question_names = list(space.attribute_names)
        truth = np.array(
            [[space.truth[m][q] for q in self.question_names]
             for m in self.intent_names]
        )
        # noise: scalar eps, or (false_yes, false_no) for a personalized
        # asymmetric channel: P(yes|T) = fp + (1 - fp - fn) * T
        fp, fn = (noise, noise) if np.isscalar(noise) else noise
        self.L = fp + (1.0 - fp - fn) * truth  # (M, Q): P(yes | m, q)
        self.policy = policy
        self.alpha_max = float(alpha_max)
        self.beam = beam
        self.depth = depth if policy == "aria" else 1

        m = len(self.intent_names)
        if prior is None:
            self.p = np.full(m, 1.0 / m)
        else:
            v = np.array([prior[name] for name in self.intent_names], float)
            self.p = v / v.sum()
        self.available = np.ones(self.L.shape[1], dtype=bool)
        self.asked = []

    # objective

    def alpha_of(self, p):
        """Annealing rule: Renyi order = 1 + posterior odds of the MAP intent."""
        if self.policy == "shannon":
            return 1.0
        if self.policy == "gini":
            return 2.0
        pmax = min(float(p.max()), 1.0 - 1e-12)
        return min(self.alpha_max, 1.0 + pmax / (1.0 - pmax))

    def _split(self, p, idx):
        """Marginal P(yes) and both renormalized posteriors for questions idx."""
        L = self.L[:, idx]
        w_yes = p[:, None] * L
        w_no = p[:, None] * (1.0 - L)
        py = w_yes.sum(axis=0)
        pn = w_no.sum(axis=0)
        return py, w_yes / np.maximum(py, _TINY), w_no / np.maximum(pn, _TINY)

    def gains(self, p, idx, alpha):
        """Expected Renyi-alpha entropy reduction for each question in idx."""
        py, post_yes, post_no = self._split(p, idx)
        h0 = renyi_entropy_cols(p[:, None], alpha)[0]
        h_yes = renyi_entropy_cols(post_yes, alpha)
        h_no = renyi_entropy_cols(post_no, alpha)
        return h0 - (py * h_yes + (1.0 - py) * h_no), py, post_yes, post_no

    # selection

    def best_question(self):
        idx = np.flatnonzero(self.available)
        if idx.size == 0:
            return None
        alpha = self.alpha_of(self.p)
        g, py, post_yes, post_no = self.gains(self.p, idx, alpha)

        if self.depth <= 1 or idx.size == 1:
            return self.question_names[idx[int(np.argmax(g))]]

        # Depth-2 expectimax on the top-`beam` myopic candidates.
        # Score = expected final H_alpha after TWO questions, evaluated at the
        # root's alpha for the whole subtree. (Naively adding step gains is
        # wrong: Renyi gains do not telescope, so "null question now, good
        # question later" would tie or beat "good question now" and the
        # engine procrastinates. Scoring the final posterior directly makes
        # the two orders exactly equal, and the strict-improvement tie-break
        # below then keeps the myopically better question.)
        h0 = renyi_entropy_cols(self.p[:, None], alpha)[0]
        order = np.argsort(g)[::-1][: self.beam]
        best_j, best_v = int(order[0]), -np.inf
        for j in order:
            j = int(j)
            rest = idx[idx != idx[j]]
            expected_final = 0.0
            for pa, child in ((py[j], post_yes[:, j]),
                              (1.0 - py[j], post_no[:, j])):
                if pa <= 1e-12:
                    continue
                h_child = renyi_entropy_cols(child[:, None], alpha)[0]
                if rest.size == 0:
                    expected_final += pa * h_child
                    continue
                g2, _, _, _ = self.gains(child, rest, alpha)
                expected_final += pa * float((h_child - g2).min())
            v = h0 - expected_final
            if v > best_v + 1e-12:
                best_v, best_j = v, j
        return self.question_names[idx[best_j]]

    # state

    def observe(self, attr, answer):
        q = self.question_names.index(attr)
        if answer == YES:
            self.p = self.p * self.L[:, q]
        elif answer == NO:
            self.p = self.p * (1.0 - self.L[:, q])
        elif answer != UNSURE:
            raise ValueError(f"answer must be yes/no/unsure, got {answer!r}")
        total = self.p.sum()
        if total > 0.0:
            self.p = self.p / total
        self.available[q] = False
        self.asked.append((attr, answer))

    def confidence(self):
        return float(self.p.max())

    def guess(self):
        return self.intent_names[int(np.argmax(self.p))]

    def top(self, k=3):
        order = np.argsort(self.p)[::-1][:k]
        return [(self.intent_names[i], float(self.p[i])) for i in order]

    def information_gain(self, attr):
        """Myopic gain (bits) of one question at the current annealed alpha."""
        q = self.question_names.index(attr)
        g, _, _, _ = self.gains(self.p, np.array([q]), self.alpha_of(self.p))
        return float(g[0])

    def bayes_factor(self):
        """Leader vs runner-up odds ratio (MSPRT-style stopping evidence)."""
        s = np.sort(self.p)[::-1]
        return float(s[0] / max(s[1], _TINY))
