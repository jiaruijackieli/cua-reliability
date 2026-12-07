#!/usr/bin/env python3
"""Does machine context + learned history actually help, and by how much?

Simulated world with deliberate MODEL MISMATCH so the hand-crafted context
model cannot cheat:

  * Context is sampled first (hour bucket, day type, running-app flags).
  * The world's true context->intent lifts are the hand-crafted lifts
    perturbed per (token, intent) by exp(N(0, sigma)) — the engine's
    hand-crafted model is systematically wrong about the world.
  * The true intent is drawn from P*(m | c) proportional to the world lifts.
  * "History" arms sample N confirmed sessions from the same world and let
    the shrinkage learner (intent_engine.prior) blend them in.

Arms: uniform prior | hand-crafted context prior | context + N sessions.
Metrics: prior entropy reduction (bits) and acc@k with the shannon policy,
same noisy answer channel as benchmark.py (eps = 8%).

Theory yardstick: the converse bound E[#questions] >= H(prior)/C(eps) says
each bit of prior sharpening is worth ~1/C(0.08) = 1.67 questions.
"""

import math
import random
from collections import defaultdict

from intent_engine.aria import AriaEngine, YES, NO
from intent_engine.prior import ContextPrior
from intent_engine.space import IntentSpace

CHECKPOINTS = (3, 5, 8)
SIM_NOISE = 0.08
SIGMA = 0.4  # log-lift perturbation: hand-crafted model mismatch vs world

HOUR_P = [("hour=morning", .25), ("hour=afternoon", .30),
          ("hour=evening", .30), ("hour=night", .15)]
APP_P = {"browser": .85, "terminal": .25, "ide": .20, "mail": .30,
         "chat": .50, "meeting": .15, "media": .40, "office": .30,
         "game": .15, "design": .10}


def build_world(space, handcrafted, rng):
    tokens = ([h for h, _ in HOUR_P] + ["day=weekday", "day=weekend"]
              + [f"apps:{a}" for a in APP_P])
    world = defaultdict(dict)
    for t in tokens:
        for m in space.intent_names:
            h = handcrafted.get(t, {}).get(m, 1.0)
            world[t][m] = h * math.exp(rng.gauss(0.0, SIGMA))
    return world


def sample_context(rng):
    r, acc = rng.random(), 0.0
    hour = HOUR_P[-1][0]
    for tok, p in HOUR_P:
        acc += p
        if r < acc:
            hour = tok
            break
    tokens = [hour, "day=weekday" if rng.random() < 5 / 7 else "day=weekend"]
    tokens += [f"apps:{a}" for a, p in APP_P.items() if rng.random() < p]
    return tokens


def sample_intent(space, world, tokens, rng):
    weights = []
    for m in space.intent_names:
        w = 1.0
        for t in tokens:
            w *= world[t][m]
        weights.append(w)
    total = sum(weights)
    r, acc = rng.random() * total, 0.0
    for m, w in zip(space.intent_names, weights):
        acc += w
        if r < acc:
            return m
    return space.intent_names[-1]


def make_prior_model(space, n_history, world, rng):
    cp = ContextPrior(space, history_path="/dev/null/nonexistent")
    cp.history_path = None  # never written in this experiment
    sessions = []
    for _ in range(n_history):
        tokens = sample_context(rng)
        sessions.append({"time": 0, "tokens": tokens,
                         "intent": sample_intent(space, world, tokens, rng)})
    cp.sessions = sessions
    cp._recount()
    return cp


def main():
    rng = random.Random(0)
    space = IntentSpace.load()
    cp_probe = ContextPrior(space, history_path="/dev/null/nonexistent")
    world = build_world(space, cp_probe.handcrafted, rng)

    trials = 800
    cases = [(sample_context(rng),) for _ in range(trials)]
    cases = [(t, sample_intent(space, world, t, rng)) for (t,) in cases]

    arms = [("uniform", None),
            ("handcrafted", make_prior_model(space, 0, world, rng)),
            ("+100 sessions", make_prior_model(space, 100, world, rng)),
            ("+400 sessions", make_prior_model(space, 400, world, rng)),
            ("+1600 sessions", make_prior_model(space, 1600, world, rng))]

    print(f"{trials} trials | {len(space)} intents | answer noise {SIM_NOISE:.0%} | "
          f"world mismatch sigma={SIGMA}")
    header = "".join(f"{f'acc@{k}':>9}" for k in CHECKPOINTS)
    print(f"\n{'prior':<15}{'bits':>6}{header}")
    print("-" * (21 + 9 * len(CHECKPOINTS)))

    for name, cp in arms:
        arng = random.Random(1)
        correct = {k: 0 for k in CHECKPOINTS}
        bits = 0.0
        for tokens, true_intent in cases:
            if cp is None:
                prior = None
            else:
                prior, info = cp.compute(tokens)
                bits += info["bits_gained"]
            eng = AriaEngine(space, noise=SIM_NOISE, policy="shannon",
                             prior=prior)
            for i in range(1, max(CHECKPOINTS) + 1):
                attr = eng.best_question()
                p_yes = SIM_NOISE + (1 - 2 * SIM_NOISE) * space.truth[true_intent][attr]
                eng.observe(attr, YES if arng.random() < p_yes else NO)
                if i in correct:
                    correct[i] += eng.guess() == true_intent
        row = "".join(f"{correct[k] / trials:>9.1%}" for k in CHECKPOINTS)
        print(f"{name:<15}{bits / trials:>6.2f}{row}")


if __name__ == "__main__":
    main()
