"""Belief over intentions: entropy, information gain, Bayesian updating.

The likelihood model is the whole contract with the user.  For a question q and
an intention i, the chance a YES comes back is:

    P(YES | i) = 1 - eps     if q is True  for i
                 eps         if q is False for i
                 0.5         if q is AMBIGUOUS for i

`eps` folds human answer noise into the likelihood rather than treating it as a
transmission problem: a misunderstood question stays misunderstood, so asking it
twice buys nothing and the model must not pretend otherwise.

Information gain is the mutual information between the answer and the intention,
IG(q) = H(b) - E_a[ H(b | a) ], in bits.
"""

from math import log2

from . import workflows

YES = True
NO = False

# Probability the answer comes back flipped relative to the truth table.
DEFAULT_ANSWER_NOISE = 0.02


def normalize(weights):
    total = sum(weights.values())
    assert total > 0, "belief collapsed to zero mass"
    return {k: v / total for k, v in weights.items()}


def entropy(belief):
    """Shannon entropy of a distribution, in bits."""
    return -sum(p * log2(p) for p in belief.values() if p > 0)


def likelihood(truth, answer, eps):
    """P(answer | intention), given the truth-table entry for that intention."""
    if truth is None:                 # question meaningless here -> coin flip
        return 0.5
    correct = 1.0 - eps
    if answer == YES:
        return correct if truth else eps
    return eps if truth else correct


def update(belief, question, answer, eps=DEFAULT_ANSWER_NOISE):
    """Bayes: posterior over intentions after one observed bit."""
    posterior = {
        i: p * likelihood(question.answer_for(i), answer, eps)
        for i, p in belief.items()
    }
    return normalize(posterior)


def answer_probability(belief, question, answer, eps=DEFAULT_ANSWER_NOISE):
    """Predictive P(answer) under the current belief."""
    return sum(
        p * likelihood(question.answer_for(i), answer, eps)
        for i, p in belief.items()
    )


def information_gain(belief, question, eps=DEFAULT_ANSWER_NOISE):
    """Expected reduction in entropy, in bits, from asking `question`."""
    before = entropy(belief)
    expected = 0.0
    for answer in (YES, NO):
        p_answer = answer_probability(belief, question, answer, eps)
        if p_answer <= 0:
            continue
        expected += p_answer * entropy(update(belief, question, answer, eps))
    return before - expected


def best_question(belief, questions, asked=(), eps=DEFAULT_ANSWER_NOISE):
    """argmax_q IG(q), skipping questions already asked this episode.

    Already-asked questions are excluded rather than re-scored: under this
    likelihood model the user's answers are correlated, so a repeat is not an
    independent sample and its apparent gain would be an artefact of eps.
    """
    pool = [q for q in questions if q.key not in set(asked)]
    if not pool:
        return None, 0.0
    scored = [(information_gain(belief, q, eps), q) for q in pool]
    gain, question = max(scored, key=lambda sq: (sq[0], sq[1].key))
    return question, gain


def action_support(belief, cursors):
    """Total probability mass whose next step is each action.

    `cursors` maps intention -> how many of its workflow steps are already done.
    Intentions that have finished their workflow support nothing.
    """
    support = {}
    for intention, p in belief.items():
        action = workflows.next_action(intention, cursors[intention])
        if action is None:
            continue
        support[action] = support.get(action, 0.0) + p
    return support


def best_action(belief, cursors):
    """The next action with the most probability mass behind it."""
    support = action_support(belief, cursors)
    if not support:
        return None, 0.0
    action, mass = max(support.items(), key=lambda am: (am[1], am[0].name))
    return action, mass


def most_likely(belief):
    intention, p = max(belief.items(), key=lambda ip: (ip[1], ip[0]))
    return intention, p


def ranked(belief):
    return sorted(belief.items(), key=lambda ip: (-ip[1], ip[0]))
