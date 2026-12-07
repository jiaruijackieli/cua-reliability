#!/usr/bin/env python3
"""Interactive demo: think of something you want to do on a computer,
answer yes/no questions, and the engine infers your intent.

With context enabled (default), the session starts from a prior built from
local machine context (time, day, running apps) and your confirmed past
sessions — all stored locally in data/history.json. Confirming the final
guess teaches the prior for next time."""

import argparse

from intent_engine import IntentEngine, IntentSpace
from intent_engine.context import collect_context
from intent_engine.engine import YES, NO, UNSURE
from intent_engine.prior import ContextPrior

ANSWER_KEYS = {"y": YES, "yes": YES, "n": NO, "no": NO, "u": UNSURE, "unsure": UNSURE}


def make_engine(space, args, prior):
    if args.engine != "v1":
        try:
            from intent_engine.aria import AriaEngine
            return AriaEngine(space, noise=args.noise, prior=prior)
        except ImportError:
            if args.engine == "aria":
                raise SystemExit("the aria engine needs numpy: "
                                 "python3 -m venv .venv && .venv/bin/pip install numpy")
    return IntentEngine(space, noise=args.noise, prior=prior)


def confirm_and_learn(space, ctx_prior, tokens, guess):
    raw = input("\nWas that right? [y]es / [n]o / [s]kip > ").strip().lower()
    if raw.startswith("y"):
        ctx_prior.record(tokens, guess)
        print("recorded — the prior just got a little sharper.")
    elif raw.startswith("n"):
        names = space.intent_names
        for i, name in enumerate(names, 1):
            print(f"  {i:>2}. {name}")
        raw = input("Which number was your real intent? (enter to skip) > ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(names):
            ctx_prior.record(tokens, names[int(raw) - 1])
            print("recorded — the prior just got a little sharper.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--confidence", type=float, default=0.95,
                    help="stop once the top intent reaches this probability")
    ap.add_argument("--max-questions", type=int, default=15)
    ap.add_argument("--noise", type=float, default=0.08,
                    help="assumed answer-noise rate")
    ap.add_argument("--show-top", action="store_true",
                    help="show the top-3 hypotheses after every answer")
    ap.add_argument("--engine", choices=["aria", "v1"], default=None,
                    help="aria (annealed-Renyi, needs numpy) or v1 (stdlib); "
                         "default: aria if numpy is available")
    ap.add_argument("--no-context", action="store_true",
                    help="start from a uniform prior (ignore machine context "
                         "and history)")
    ap.add_argument("--no-learn", action="store_true",
                    help="do not ask for confirmation / record history")
    args = ap.parse_args()

    space = IntentSpace.load()

    prior, ctx_prior, tokens = None, None, []
    if not args.no_context:
        tokens, summary = collect_context()
        ctx_prior = ContextPrior(space)
        prior, info = ctx_prior.compute(tokens)
        print(f"context: {summary}")
        print(f"prior: {info['bits_gained']:.2f} bits from context "
              f"({info['history_sessions']} past sessions on record)")
        best = max(prior, key=prior.get)
        print(f"before any questions, most likely: {best} ({prior[best]:.0%})\n")

    engine = make_engine(space, args, prior)

    print("Think of something you want to do on your computer.")
    print("Answer with y (yes), n (no), or u (unsure). Ctrl-C to quit.\n")

    for i in range(1, args.max_questions + 1):
        attr = engine.best_question()
        if attr is None:
            break
        gain = engine.information_gain(attr)
        prompt = f"Q{i}: {space.questions[attr]}  [{gain:.2f} bits] > "
        while True:
            raw = input(prompt).strip().lower()
            if raw in ANSWER_KEYS:
                break
            print("  please answer y, n, or u")
        engine.observe(attr, ANSWER_KEYS[raw])

        if args.show_top:
            for name, p in engine.top(3):
                print(f"    {p:5.1%}  {name}")

        if engine.confidence() >= args.confidence:
            break

    guess = engine.guess()
    print(f"\nMy guess after {len(engine.asked)} questions "
          f"({engine.confidence():.0%} confident):")
    print(f"  -> {guess}")
    print("\nRunners-up:")
    for name, p in engine.top(4)[1:]:
        print(f"  {p:5.1%}  {name}")

    if ctx_prior is not None and not args.no_learn:
        confirm_and_learn(space, ctx_prior, tokens, guess)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nbye")
