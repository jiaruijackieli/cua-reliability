#!/usr/bin/env python3
"""Spec H measurement: does the agent need FEWER questions after repeated use?

Simulated user with true answer-noise rates (false-yes 18%, false-no 4%)
that differ from the engine default (8%/8%), and with a skewed task habit
(60% of sessions are one favorite task kind). As confirmed sessions
accumulate, the agent learns (a) the habit -> sharper prior, and (b) the
noise rates -> sharper likelihoods. Both should cut questions-to-decision
and raise first-proposal accuracy.

Reported per history size N: average questions asked before the agent's
first proposal, and how often that first proposal is the true task.
"""

import datetime
import random

from intent_engine.aria import AriaEngine, YES, NO
from onebitos.hypotheses import build_space, generate
from onebitos.personalize import Personalization
from onebitos.policy import decide

NOW = datetime.datetime(2026, 8, 12, 14, 0)
FP_TRUE, FN_TRUE = 0.18, 0.04
FAVORITE_SHARE = 0.6


def make_ctx():
    ev = {"title": "Project sync",
          "start": NOW + datetime.timedelta(minutes=30),
          "attendees": ["sam@example.com", "ana@example.com"]}
    return {"now": NOW, "hour_bucket": "afternoon", "day_type": "weekday",
            "frontmost_app": None, "window_title": None,
            "app_categories": ["browser", "mail", "media"],
            "recent_files": ["/tmp/report.docx", "/tmp/notes.txt"],
            "events": [ev], "contacts": []}


def sample_task(hyps, favorite, rng):
    concrete = [h for h in hyps if not h.null]
    if rng.random() < FAVORITE_SHARE:
        return favorite
    return rng.choice(concrete)


def noisy_answer(hyp, attr, rng):
    truthful = hyp.attrs.get(attr, 0.0) >= 0.5
    if truthful:
        return NO if rng.random() < FN_TRUE else YES
    return YES if rng.random() < FP_TRUE else NO


def simulate_session(ctx, sessions, true_task_kindsel, rng, budget=8):
    """One agent conversation. Returns (questions_before_proposal,
    first_proposal_correct, session_record)."""
    pers = Personalization(history_path=None)
    pers.sessions = sessions
    hyps = generate(ctx, sessions)
    by_name = {h.name: h for h in hyps}
    space, prior = build_space(hyps)
    truth_by_kind = {h.kind: h.attrs for h in hyps}
    noise = pers.noise_rates(lambda k, q: truth_by_kind.get(k, {}).get(q))

    favorite = next(h for h in hyps if h.kind == "running_late")
    true_task = true_task_kindsel(hyps, favorite, rng)

    engine = AriaEngine(space, noise=noise, prior=prior)
    qa, asked, done_keys = [], 0, set()
    while True:
        d = decide(engine, by_name, asked, budget, done_keys)
        if d.verb == "ask":
            ans = noisy_answer(true_task, d.question, rng)
            engine.observe(d.question, ans)
            qa.append((d.question, ans))
            asked += 1
        elif d.verb == "shared_act":
            done_keys.add((d.action.kind,
                           tuple(sorted(d.action.params.items()))))
        elif d.verb == "propose":
            correct = d.hypothesis.name == true_task.name
            record = {"kind": true_task.kind, "contact": true_task.contact,
                      "qa": [list(x) for x in qa], "tokens": [],
                      "avg_answer_seconds": None}
            return asked, correct, record
        else:
            record = {"kind": true_task.kind, "contact": true_task.contact,
                      "qa": [list(x) for x in qa], "tokens": [],
                      "avg_answer_seconds": None}
            return asked, False, record


def main():
    rng = random.Random(0)
    ctx = make_ctx()
    trials = 400

    print(f"user: fp={FP_TRUE:.0%} fn={FN_TRUE:.0%}, "
          f"{FAVORITE_SHARE:.0%} of sessions are the favorite task | "
          f"{trials} evaluation sessions per point\n")
    print(f"{'history N':>9} {'questions to proposal':>22} "
          f"{'first proposal correct':>23}")
    print("-" * 58)

    for n_hist in (0, 20, 80, 320):
        # build history by running the simulator forward
        hrng = random.Random(1000 + n_hist)
        sessions = []
        while len(sessions) < n_hist:
            _, _, rec = simulate_session(ctx, sessions, sample_task, hrng)
            sessions.append(rec)
        # evaluate
        erng = random.Random(7)
        q_tot, ok_tot = 0, 0
        for _ in range(trials):
            q, ok, _ = simulate_session(ctx, sessions, sample_task, erng)
            q_tot += q
            ok_tot += ok
        print(f"{n_hist:>9} {q_tot / trials:>22.2f} {ok_tot / trials:>22.1%}")


if __name__ == "__main__":
    main()
