#!/usr/bin/env python3
"""Benchmark: ARIA vs greedy baselines for binary active intent extraction.

Each trial draws a true intent uniformly; a simulated user answers each
yes/no question through a binary symmetric channel (truth value + answer
noise). Every strategy shares the exact same Bayesian posterior update —
only the question ORDER differs — so the gap between rows is purely the
value of the selection policy.

Strategies:
  aria     annealed-Renyi objective (alpha = 1 + MAP odds) + depth-2 beam
           expectimax lookahead
  aria-1   annealed-Renyi, myopic (ablation: no lookahead)
  shannon  greedy Shannon information gain (the classic v1 algorithm)
  gini     greedy Renyi-2 gain (EC^2 / pair-cutting style)
  random   random question order
  fixed    file order

Also reported: the information-theoretic converse. Noisy yes/no answers
form a BSC with capacity C(eps) = 1 - h2(eps) bits/question, so NO policy
can reliably identify M intents in fewer than log2(M)/C(eps) questions.
"""

import argparse
import math
import random
import time

import numpy as np

from intent_engine import IntentSpace
from intent_engine.aria import AriaEngine, YES, NO, bsc_capacity

CHECKPOINTS = (3, 5, 8, 12)
POLICY_STRATEGIES = {"aria": "aria", "aria-1": "aria-1",
                     "shannon": "shannon", "gini": "gini"}


def wilson_interval(k, n, z=1.96):
    """95% Wilson score interval for a binomial proportion."""
    if n == 0:
        return 0.0, 0.0
    phat = k / n
    denom = 1 + z * z / n
    center = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / denom
    return center - half, center + half


def run_trial(space, strategy, true_intent, rng, *, engine_noise, sim_noise):
    """Returns ({checkpoint: correct}, seconds spent selecting questions)."""
    engine = AriaEngine(space, noise=engine_noise,
                        policy=POLICY_STRATEGIES.get(strategy, "shannon"))
    if strategy in POLICY_STRATEGIES:
        order = None
    else:
        order = list(space.attribute_names)
        if strategy == "random":
            rng.shuffle(order)

    results, sel_time = {}, 0.0
    for i in range(1, max(CHECKPOINTS) + 1):
        if order is None:
            t0 = time.perf_counter()
            attr = engine.best_question()
            sel_time += time.perf_counter() - t0
        else:
            attr = order[i - 1]
        p_yes = sim_noise + (1 - 2 * sim_noise) * space.truth[true_intent][attr]
        engine.observe(attr, YES if rng.random() < p_yes else NO)
        if i in CHECKPOINTS:
            results[i] = engine.guess() == true_intent
    return results, sel_time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=2000)
    ap.add_argument("--sim-noise", type=float, default=0.08)
    ap.add_argument("--engine-noise", type=float, default=0.08)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    space = IntentSpace.load()
    rng = random.Random(args.seed)
    truths = [rng.choice(space.intent_names) for _ in range(args.trials)]

    m = len(space)
    cap = bsc_capacity(args.sim_noise)
    bound = math.log2(m) / cap if cap > 0 else float("inf")
    print(f"{args.trials} trials | {m} intents | "
          f"{len(space.attribute_names)} questions | answer noise {args.sim_noise:.0%}")
    print(f"channel capacity C = {cap:.3f} bits/question -> converse bound: "
          f"no policy can reliably identify an intent in < {bound:.1f} questions\n")

    header = "".join(f"{f'acc@{k}':>8}" for k in CHECKPOINTS)
    print(f"{'strategy':<9}{header}   {'acc@5 95% CI':>14} {'ms/question':>12}")
    print("-" * (9 + 8 * len(CHECKPOINTS) + 30))

    for strategy in ("aria", "aria-1", "shannon", "gini", "random", "fixed"):
        srng = random.Random(args.seed + 1)
        correct = {k: 0 for k in CHECKPOINTS}
        total_time = 0.0
        for true_intent in truths:
            outcome, sel_time = run_trial(
                space, strategy, true_intent, srng,
                engine_noise=args.engine_noise, sim_noise=args.sim_noise)
            total_time += sel_time
            for k, ok in outcome.items():
                correct[k] += ok
        row = "".join(f"{correct[k] / args.trials:>8.1%}" for k in CHECKPOINTS)
        lo, hi = wilson_interval(correct[5], args.trials)
        ms = 1000 * total_time / (args.trials * max(CHECKPOINTS))
        timing = f"{ms:>12.3f}" if strategy in POLICY_STRATEGIES else f"{'-':>12}"
        print(f"{strategy:<9}{row}   [{lo:5.1%},{hi:5.1%}]{timing}")


if __name__ == "__main__":
    main()
