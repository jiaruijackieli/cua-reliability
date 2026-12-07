"""Run one episode two ways and count binary activations.

Policies
--------
OneBitOS
    Act whenever some next action has >= ACT_THRESHOLD of the belief mass
    behind it; otherwise ask the highest-information-gain question.  Confidence
    is required about the *action*, never about the intention.

InfoGain Ask-Until-Confident (baseline)
    Keep asking the highest-information-gain question until one intention holds
    >= CONFIDENCE_THRESHOLD, then run that intention's workflow start to finish.

Both pay one binary activation per question and one per gated confirmation, and
both face the same oracle user holding the same hidden intention.

    python3 -m onebitos.demo            # the episode, then the comparison
    python3 -m onebitos.demo --sweep    # comparison across answer-noise levels
"""

import argparse
import random
import sys

from . import belief as bel
from . import questions as qs
from . import workflows as wf
from .tasks import TASK

ACT_THRESHOLD = 0.85          # P(action valid) needed to move without asking
CONFIDENCE_THRESHOLD = 0.90   # P(intention) the baseline needs before moving
MAX_STEPS = 40

RULE = "=" * 60


# oracle user

class User:
    """The hidden intention, and a user who answers one bit at a time."""

    def __init__(self, intention, noise=0.0, seed=0):
        self.intention = intention
        self.noise = noise
        self.rng = random.Random(seed)

    def answer(self, question):
        truth = question.answer_for(self.intention)
        if truth is None:                     # meaningless question -> guess
            return self.rng.random() < 0.5
        if self.rng.random() < self.noise:    # slipped bit
            return not truth
        return truth

    def confirm(self, executed, action):
        """YES iff running `action` now still matches what the user wanted."""
        plan = wf.WORKFLOWS[self.intention]
        step = len(executed)
        return step < len(plan) and plan[step] == action


# transcript

class Episode:
    def __init__(self, policy, user, verbose):
        self.policy = policy
        self.user = user
        self.verbose = verbose
        self.activations = 0
        self.questions_asked = 0
        self.confirms = 0
        self.executed = []
        self.status = "RUNNING"

    def say(self, line):
        if self.verbose:
            print(line)

    def show_beliefs(self, title, belief):
        if not self.verbose:
            return
        print(title)
        for slug, p in bel.ranked(belief):
            print(f"  {TASK.label(slug):<20}{p * 100:5.1f}%")

    def ask(self, question, belief, eps):
        answer = self.user.answer(question)
        self.activations += 1
        self.questions_asked += 1
        self.say(f"ASK: {question.text}")
        self.say(f"USER: {'YES' if answer else 'NO'}")
        return bel.update(belief, question, answer, eps)

    def act(self, action, forced=False):
        if action.gated:
            ok = self.user.confirm(self.executed, action)
            self.activations += 1
            self.confirms += 1
            self.say(f"CONFIRM: {action.confirm_text}")
            self.say(f"USER: {'YES' if ok else 'NO'}")
            if not ok:
                self.status = "ABORTED"
                self.say("ABORT: confirmation refused")
                return False
        self.executed.append(action)
        self.say(f"ACT{'*' if forced else ''}: {action.name}")
        return True

    def finish(self):
        if self.status == "RUNNING":
            plan = list(wf.WORKFLOWS[self.user.intention])
            self.status = "SUCCESS" if self.executed == plan else "WRONG_WORKFLOW"
        self.say(self.status)
        self.say(f"Binary activations: {self.activations}")
        return self

    @property
    def success(self):
        return self.status == "SUCCESS"


# policies

def run_onebitos(user, eps=bel.DEFAULT_ANSWER_NOISE, verbose=True):
    ep = Episode("OneBitOS", user, verbose)
    belief = dict(TASK.prior)
    cursors = {i: 0 for i in TASK.intentions}
    asked = []

    ep.say(f"TRUE INTENT: {TASK.label(user.intention)}")
    ep.show_beliefs("Initial beliefs:", belief)

    for _ in range(MAX_STEPS):
        leader, _ = bel.most_likely(belief)
        if cursors[leader] >= len(wf.WORKFLOWS[leader]):
            break                                     # leading plan is complete

        action, mass = bel.best_action(belief, cursors)
        if action is None:
            break

        if mass >= ACT_THRESHOLD:
            if not ep.act(action):
                return ep.finish()
            for i in TASK.intentions:                 # only supporters advance
                if wf.next_action(i, cursors[i]) == action:
                    cursors[i] += 1
            continue

        question, _gain = bel.best_question(belief, qs.QUESTIONS, asked, eps)
        if question is None:                          # no bits left to spend
            if not ep.act(action, forced=True):
                return ep.finish()
            for i in TASK.intentions:
                if wf.next_action(i, cursors[i]) == action:
                    cursors[i] += 1
            continue

        asked.append(question.key)
        belief = ep.ask(question, belief, eps)
        ep.show_beliefs("Updated beliefs:", belief)

    return ep.finish()


def run_ask_until_confident(user, eps=bel.DEFAULT_ANSWER_NOISE, verbose=True):
    ep = Episode("Ask-Until-Confident", user, verbose)
    belief = dict(TASK.prior)
    asked = []

    ep.say(f"TRUE INTENT: {TASK.label(user.intention)}")
    ep.show_beliefs("Initial beliefs:", belief)

    while bel.most_likely(belief)[1] < CONFIDENCE_THRESHOLD:
        question, _gain = bel.best_question(belief, qs.QUESTIONS, asked, eps)
        if question is None:
            break
        asked.append(question.key)
        belief = ep.ask(question, belief, eps)
        ep.show_beliefs("Updated beliefs:", belief)

    target, p = bel.most_likely(belief)
    ep.say(f"COMMIT: {TASK.label(target)} ({p * 100:.1f}%)")
    for action in wf.WORKFLOWS[target]:
        if not ep.act(action):
            break
    return ep.finish()


POLICIES = {
    "OneBitOS": run_onebitos,
    "Ask-Until-Confident": run_ask_until_confident,
}


# experiment

def compare(user_factory, eps, verbose=True):
    results = {}
    for name in ("Ask-Until-Confident", "OneBitOS"):
        if verbose:
            print(f"\n{RULE}\n{name}\n{RULE}")
        results[name] = POLICIES[name](user_factory(), eps=eps, verbose=verbose)
    return results


def print_result(results):
    base = results["Ask-Until-Confident"]
    ours = results["OneBitOS"]
    print(f"\n{RULE}\nRESULT\n{RULE}")
    for ep in (base, ours):
        print(f"{ep.policy}")
        print(f"Binary activations: {ep.activations}")
        print(f"Success: {'YES' if ep.success else 'NO (' + ep.status + ')'}")
    if base.activations:
        cut = (base.activations - ours.activations) / base.activations
        print(f"Activation reduction: {cut * 100:.0f}%")
    print(RULE)


def sweep(true_intention, levels):
    print(f"\n{RULE}\nANSWER-NOISE SWEEP\n{RULE}")
    print(f"{'eps':>6}  {'ask-until-confident':>20}  {'onebitos':>10}  {'reduction':>10}")
    for eps in levels:
        res = compare(lambda: User(true_intention, noise=0.0), eps, verbose=False)
        base = res["Ask-Until-Confident"].activations
        ours = res["OneBitOS"].activations
        cut = (base - ours) / base * 100 if base else 0.0
        ok = "" if all(e.success for e in res.values()) else "  (a policy failed)"
        print(f"{eps:>6.2f}  {base:>20}  {ours:>10}  {cut:>9.0f}%{ok}")
    print(RULE)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--intention", default="EMAIL_MS_SMITH", choices=TASK.intentions)
    ap.add_argument("--eps", type=float, default=bel.DEFAULT_ANSWER_NOISE,
                    help="answer noise the engine assumes (default: %(default)s)")
    ap.add_argument("--user-noise", type=float, default=0.0,
                    help="probability the oracle user actually flips a bit")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--sweep", action="store_true",
                    help="run the comparison across a range of eps")
    args = ap.parse_args(argv)

    TASK.check()
    qs.check(TASK.intentions)
    wf.check(TASK.intentions)

    if args.sweep:
        sweep(args.intention, (0.02, 0.05, 0.10, 0.15, 0.20))
        return 0

    factory = lambda: User(args.intention, noise=args.user_noise, seed=args.seed)
    print_result(compare(factory, args.eps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
