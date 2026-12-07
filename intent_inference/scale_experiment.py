#!/usr/bin/env python3
"""Scaling experiment: does smarter question selection matter as the intent
space grows?

Generates synthetic intent spaces (M intents x Q questions, truth values
drawn from {0.05, 0.25, 0.75, 0.95}), simulates noisy users, and compares
selection policies at several question budgets. Also times one selection
step to demonstrate the vectorized engine's scalability.
"""

import argparse
import random
import time

import numpy as np

from intent_engine.aria import AriaEngine, YES, NO
from intent_engine.space import IntentSpace


def synthetic_space(m, q, rng):
    levels = [0.05, 0.25, 0.75, 0.95]
    attrs = {f"q{j}": f"question {j}?" for j in range(q)}
    intents = {
        f"intent_{i}": {f"q{j}": rng.choice(levels) for j in range(q)}
        for i in range(m)
    }
    return IntentSpace(attrs, intents)


def accuracy_run(space, policy, truths, checkpoints, seed, sim_noise=0.08):
    rng = random.Random(seed)
    if policy in ("random",):
        engine_policy = "shannon"
    else:
        engine_policy = policy
    correct = {k: 0 for k in checkpoints}
    for t in truths:
        eng = AriaEngine(space, noise=sim_noise, policy=engine_policy)
        order = None
        if policy == "random":
            order = rng.sample(space.attribute_names, max(checkpoints))
        for i in range(1, max(checkpoints) + 1):
            attr = order[i - 1] if order else eng.best_question()
            p_yes = sim_noise + (1 - 2 * sim_noise) * space.truth[t][attr]
            eng.observe(attr, YES if rng.random() < p_yes else NO)
            if i in correct:
                correct[i] += eng.guess() == t
    n = len(truths)
    return {k: v / n for k, v in correct.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=400)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    rng = random.Random(args.seed)

    print("=== accuracy vs intent-space size (8% answer noise) ===")
    for m, q, checkpoints in ((128, 50, (8, 12, 16)), (1024, 60, (12, 16, 20))):
        space = synthetic_space(m, q, rng)
        truths = [rng.choice(space.intent_names) for _ in range(args.trials)]
        print(f"\nM={m} intents, Q={q} questions, {args.trials} trials "
              f"(chance = {1/m:.2%})")
        header = "".join(f"{f'acc@{k}':>9}" for k in checkpoints)
        print(f"  {'policy':<9}{header}")
        for policy in ("aria", "aria-1", "shannon", "gini", "random"):
            acc = accuracy_run(space, policy, truths, checkpoints, args.seed + 1)
            row = "".join(f"{acc[k]:>9.1%}" for k in checkpoints)
            print(f"  {policy:<9}{row}")

    print("\n=== selection speed (vectorized engine, myopic policy) ===")
    print(f"  {'M':>6} {'Q':>4} {'ms/selection':>13}")
    for m, q in ((32, 22), (512, 50), (4096, 60), (16384, 80)):
        space = synthetic_space(m, q, rng)
        eng = AriaEngine(space, policy="shannon")
        eng.best_question()  # warm up
        t0 = time.perf_counter()
        reps = 20
        for _ in range(reps):
            eng.best_question()
        ms = 1000 * (time.perf_counter() - t0) / reps
        print(f"  {m:>6} {q:>4} {ms:>13.2f}")


if __name__ == "__main__":
    main()
