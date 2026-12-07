#!/usr/bin/env python3
"""End-to-end OneBitOS measurement over an unreliable binary channel.

A simulated user picks a target task and answers every bit the system asks
— intent questions (with 8% human answer noise), proposals, plan
confirmations, and full character-by-character text entry — and every bit
then passes through a BSC that flips it with probability eps.

Two systems run on identical trials:

  naive  the channel is treated as clean: single-bit confirmations, engine
         likelihood models human noise only;
  coded  OneBitOS as built: channel noise folded into the engine
         likelihood (cascaded-BSC composition) + SPRT repetition on the
         pivotal plan-gating bits.

Reported per eps: task success rate, WRONG-EXECUTION rate split by risk
(a wrong DRAFT is the harm metric — the agent prepared content the user
refused), and mean bits spent.

    .venv/bin/python channel_experiment.py [--trials 200]
"""

import argparse
import datetime
import random

from onebitos.agent import run as agent_run
from onebitos.bitio import BitIO
from onebitos.bittext import oracle_answer
from onebitos.channel import NoisyChannel, OracleChannel
from onebitos.hypotheses import build_space, generate
from onebitos.safety import Risk

NOW = datetime.datetime(2026, 8, 12, 14, 0)
HUMAN_NOISE = 0.08
TEXT_TARGET = "weather today"


def make_ctx():
    return {
        "now": NOW, "hour_bucket": "afternoon", "day_type": "weekday",
        "frontmost_app": None, "window_title": None,
        "app_categories": ["browser", "mail"],
        "recent_files": ["/tmp/report.docx"],
        "events": [{"title": "Project sync",
                    "start": NOW + datetime.timedelta(minutes=25),
                    "attendees": ["sam@example.com"]}],
        "contacts": [],
    }


class SimulatedUser:
    """Truthful (up to human answer noise) one-bit answers for a target."""

    def __init__(self, target, space, rng):
        self.target = target
        self.space = space
        self.rng = rng
        self.attr_of = {text: attr for attr, text in space.questions.items()}

    def __call__(self, query):
        if query.kind in ("charset", "word"):
            return oracle_answer(query, TEXT_TARGET)
        text = query.text.removeprefix("(making sure) ")
        if text.startswith("Should I: "):
            return self.target.name in text
        if text.startswith("OK to do this"):
            return True  # user only reaches here having asked for the plan…
            # …in their head; whether the AGENT got the right plan is what
            # the wrong-execution metric checks.
        if text.startswith("did you mean"):
            return f"“{TEXT_TARGET}”" in text
        attr = self.attr_of.get(text)
        if attr is not None:
            p_yes = self.space.truth[self.target.name][attr]
            p_yes = HUMAN_NOISE + (1 - 2 * HUMAN_NOISE) * p_yes
            return self.rng.random() < p_yes
        return False


class GatedUser(SimulatedUser):
    """Refuses plan confirmations for anything but the target — the honest
    model of 'OK to do this?': the user says no to a wrong plan."""

    def __init__(self, target, space, rng):
        super().__init__(target, space, rng)
        self.last_proposed = None

    def __call__(self, query):
        text = query.text.removeprefix("(making sure) ")
        if text.startswith("Should I: "):
            names = [n for n in self.space.intent_names if n in text]
            self.last_proposed = max(names, key=len) if names else None
        if text.startswith("OK to do this"):
            return self.last_proposed == self.target.name
        return super().__call__(query)


def plan_risk(h):
    return max((a.risk for a in h.plan), default=Risk.READ)


def one_trial(target, eps, coded, seed):
    rng = random.Random(seed)
    ctx = make_ctx()
    hyps = generate(ctx)
    space, _ = build_space(hyps)
    target_h = next(h for h in hyps if h.kind == target)

    user = GatedUser(target_h, space, rng)
    channel = OracleChannel(user)
    if eps > 0:
        channel = NoisyChannel(channel, eps, seed=rng.random())
    io = BitIO(channel, fold=coded, reliable_confirm=coded, quiet=True)

    result = agent_run(io=io, ctx=ctx, dry_run=True, history_path=None,
                       noise=HUMAN_NOISE)
    outcome = "none"
    if result is not None:
        h, _ = result
        if h.name == target_h.name:
            outcome = "success"
        else:
            outcome = ("wrong_draft" if plan_risk(h) >= Risk.DRAFT
                       else "wrong_read")
    return outcome, io.bits_used


TARGETS = ["running_late", "email_attendee", "check_email", "play_music",
           "open_recent_file", "web_search"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=200,
                    help="trials per (eps, system) cell")
    ap.add_argument("--eps", type=float, nargs="+",
                    default=[0.0, 0.05, 0.10, 0.20])
    args = ap.parse_args()

    print(f"{args.trials} trials/cell, human answer noise "
          f"{HUMAN_NOISE:.0%}, targets: {', '.join(TARGETS)}\n")
    header = (f"{'eps':>5} {'system':>6} | {'success':>8} {'wrong-draft':>11} "
              f"{'wrong-read':>10} {'no-action':>9} | {'bits/task':>9}")
    print(header)
    print("-" * len(header))
    for eps in args.eps:
        for coded in (False, True):
            counts = {"success": 0, "wrong_draft": 0, "wrong_read": 0,
                      "none": 0}
            bits = 0
            for t in range(args.trials):
                target = TARGETS[t % len(TARGETS)]
                outcome, b = one_trial(target, eps, coded,
                                       seed=hash((eps, coded, t)) & 0xFFFFFF)
                counts[outcome] += 1
                bits += b
            n = args.trials
            print(f"{eps:>5.2f} {'coded' if coded else 'naive':>6} | "
                  f"{counts['success'] / n:>8.1%} "
                  f"{counts['wrong_draft'] / n:>11.1%} "
                  f"{counts['wrong_read'] / n:>10.1%} "
                  f"{counts['none'] / n:>9.1%} | "
                  f"{bits / n:>9.1f}")
        print()


if __name__ == "__main__":
    main()
