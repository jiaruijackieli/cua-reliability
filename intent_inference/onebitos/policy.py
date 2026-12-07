"""Ask-versus-act policy (spec E).

At each turn the agent chooses among:
  ASK         — ask the next best yes/no question (max information gain)
  SHARED_ACT  — execute a safe action shared by the likely hypotheses
                ("every likely task starts with opening Mail")
  PROPOSE     — name the MAP hypothesis and ask for go-ahead (this is
                itself one more binary question: "Should I …?")
  GIVE_UP     — the null hypothesis dominates or the budget is exhausted

Decision rule (value-guided thresholds):
  * propose once MAP confidence clears a risk-dependent threshold
    (READ 0.70, DRAFT 0.75 — a wrong proposal only costs one question,
    a right one saves several, so thresholds are deliberately moderate);
  * otherwise fire a SHARED_ACT if the top hypotheses covering >= `mass`
    posterior share their next READ-level action (identical kind+params)
    and it hasn't run yet;
  * otherwise ask, while questions remain with non-trivial gain;
  * give up gracefully when the null hypothesis is MAP at the end, rather
    than acting on garbage.
"""

from dataclasses import dataclass

from .safety import Risk

PROPOSE_THRESHOLD = {Risk.READ: 0.70, Risk.DRAFT: 0.75}
MIN_GAIN_BITS = 0.02
SHARED_MASS = 0.75


@dataclass
class Decision:
    verb: str                    # "ask" | "shared_act" | "propose" | "give_up"
    question: str | None = None
    action: object | None = None
    hypothesis: object | None = None


def _plan_risk(h):
    return max((a.risk for a in h.plan), default=Risk.READ)


def _pending(h, done_keys):
    for a in h.plan:
        if (a.kind, tuple(sorted(a.params.items()))) not in done_keys:
            return a
    return None


def shared_next_action(engine, hyps_by_name, done_keys, mass=SHARED_MASS):
    """The next action identical across top hypotheses covering >= mass."""
    covered, candidate = 0.0, None
    for name, p in engine.top(len(hyps_by_name)):
        h = hyps_by_name[name]
        if h.null:
            return None  # the null hypothesis shares no actions
        a = _pending(h, done_keys)
        if a is None or a.risk > Risk.READ:
            return None
        key = (a.kind, tuple(sorted(a.params.items())))
        if candidate is None:
            candidate, ckey = a, key
        elif key != ckey:
            return None
        covered += p
        if covered >= mass:
            return candidate
    return None


def decide(engine, hyps_by_name, asked, budget, done_keys):
    name = engine.guess()
    top = hyps_by_name[name]
    p1 = engine.confidence()

    if not top.null and p1 >= PROPOSE_THRESHOLD[_plan_risk(top)]:
        return Decision("propose", hypothesis=top)

    q = engine.best_question()
    out_of_questions = (
        q is None or asked >= budget
        or engine.information_gain(q) < MIN_GAIN_BITS
    )
    if out_of_questions:
        if top.null:
            return Decision("give_up")
        return Decision("propose", hypothesis=top)

    shared = shared_next_action(engine, hyps_by_name, done_keys)
    if shared is not None:
        return Decision("shared_act", action=shared)

    return Decision("ask", question=q)
