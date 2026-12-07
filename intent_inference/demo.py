#!/usr/bin/env python3
"""OneBitOS demo v0.1 — shared actions cut the number of user bits.

One simulated task, one screen, three panels: what the system believes, what
it is doing right now, and what it has done. The claim it exists to make
visible is exactly one:

    OneBitOS exploits actions shared across likely intents to make progress
    WITHOUT spending another user activation.

The hidden intent is "email Ms. Smith saying I'll be late". Two of the five
candidate intents (email the teacher, email the counselor) begin with the same
action, OPEN_GMAIL. Once a single bit rules out the three non-communication
intents, ~93% of the posterior mass agrees on that action — so OneBitOS runs
it instead of asking. The workflows only diverge at SELECT_RECIPIENT, which is
where the second bit is actually worth spending.

What is real here and what is staged:
  * REAL — the posterior (intent_engine.aria.AriaEngine), the shared-action
    rule (onebitos.policy.shared_next_action), the risk tiers
    (onebitos.safety.Risk), the two-layer noise model and the SPRT-decoded
    pivotal bit (onebitos.channel).
  * STAGED — the world. ACT -> OPEN_GMAIL moves a string from "Desktop" to
    "Gmail open". No network, no real mail. The point under test is the
    decision policy, not the actuator.

The demo's gate differs from the shipped agent's in one deliberate way: here
SHARE degrades to CONFIRM (the overview's risk tier 2 = "external consequence
-> explicit binary confirmation"), whereas the live macOS agent in
onebitos/safety.py denies SHARE outright because its actuator ceiling is DRAFT.
In simulation there is nothing to be irreversible about, so the demo models the
tier the research question is about.

Run:
    .venv/bin/python demo.py                 # interactive, y/n keys
    .venv/bin/python demo.py --auto          # hands-free (simulated user)
    .venv/bin/python demo.py --compare       # baseline vs OneBitOS, both arms
    .venv/bin/python demo.py --noise 0.10    # 10% binary-channel flip rate
"""

import argparse
import random
import sys
from dataclasses import dataclass, field

from intent_engine.aria import AriaEngine
from intent_engine.space import IntentSpace
from onebitos.channel import BitQuery, compose_bsc, read_reliable
from onebitos.policy import shared_next_action
from onebitos.safety import Risk

# tuning constants (all of them, in one place, so the knobs are easy to find)

HUMAN_NOISE = 0.05     # P(user mis-answers a question they understood)
SHARED_MASS = 0.75     # posterior mass that must agree before a shared ACT
MIN_GAIN_BITS = 0.02   # stop asking once the best question is this uninformative

#: MAP confidence needed to run an action of each tier with NO user bit.
#: SHARE is absent on purpose: no amount of confidence buys an external
#: consequence. That is the confidence/risk separation, in one dict.
AUTO_THRESHOLD = {Risk.READ: 0.60, Risk.DRAFT: 0.85}

BASELINE_TAU = 0.99    # ask-until-confident: identify the intent, THEN act

#: Both arms use the SAME question selector. ARIA's annealed-Renyi objective
#: is a better questioner than greedy Shannon (that is benchmark.py's
#: experiment, not this one); giving OneBitOS the better questioner here would
#: confound the effect this demo exists to isolate. So both arms ask with
#: classic max-information-gain and differ only in when they act.
QUESTION_POLICY = "shannon"

MAX_ACTIVATIONS = 15   # give up rather than interrogate forever

# the staged world

@dataclass
class DemoAction:
    """Duck-types onebitos.actions.Action for policy.shared_next_action:
    it needs .kind, .params and .risk, and nothing else."""
    kind: str
    risk: Risk
    params: dict = field(default_factory=dict)
    screen: str = ""          # what the fake screen shows once this has run

    @property
    def label(self):
        arg = next(iter(self.params.values()), None)
        return f"{self.kind}({arg})" if arg else self.kind

    def key(self):
        return (self.kind, tuple(sorted(self.params.items())))


def OPEN_GMAIL():
    return DemoAction("OPEN_GMAIL", Risk.READ, screen="Gmail — Inbox")


def COMPOSE():
    return DemoAction("COMPOSE", Risk.DRAFT, screen="Gmail — New message")


def SELECT_RECIPIENT(who):
    return DemoAction("SELECT_RECIPIENT", Risk.DRAFT, {"to": who},
                      screen=f"Gmail — New message  to: {who}")


def WRITE_MESSAGE(body):
    return DemoAction("WRITE_MESSAGE", Risk.DRAFT, {"body": body},
                      screen=f'Gmail — New message  "{body}"')


def SEND():
    return DemoAction("SEND", Risk.SHARE, screen="Gmail — Message sent")


LATE = "I'll be a few minutes late"


@dataclass
class Task:
    """A candidate intent: a question profile plus the workflow it implies."""
    name: str
    prior: float
    attrs: dict
    plan: list
    null: bool = False        # policy.shared_next_action reads this

    def __post_init__(self):
        self.plan_keys = [a.key() for a in self.plan]


# Two email intents that SHARE their opening move, three distractors that
# don't. Overlap is the independent variable this whole demo is about.
TASKS = [
    Task("Email Ms. Smith", 0.40,
         {"communicate": 1.0, "teacher": 1.0, "urgent": 0.9,
          "about_class": 0.8, "lookup": 0.05, "write_text": 1.0},
         [OPEN_GMAIL(), COMPOSE(), SELECT_RECIPIENT("Ms. Smith"),
          WRITE_MESSAGE(LATE), SEND()]),
    Task("Email counselor", 0.25,
         # "teacher" is 0.15, not 0: a counselor IS school staff, so some
         # users answer yes. Deliberately imperfect questions are the point -
         # a question bank of perfect separators would make the task trivial.
         {"communicate": 1.0, "teacher": 0.15, "urgent": 0.30,
          "about_class": 0.4, "lookup": 0.05, "write_text": 1.0},
         [OPEN_GMAIL(), COMPOSE(), SELECT_RECIPIENT("Mr. Alvarez"),
          WRITE_MESSAGE("Can we meet this week?"), SEND()]),
    Task("Check AP Lang work", 0.15,
         {"communicate": 0.05, "teacher": 0.10, "urgent": 0.20,
          "about_class": 1.0, "lookup": 0.9, "write_text": 0.1},
         [DemoAction("OPEN_CLASSROOM", Risk.READ, screen="Classroom — AP Lang"),
          DemoAction("OPEN_ASSIGNMENT", Risk.READ,
                     screen="Classroom — AP Lang — Essay 3")]),
    Task("Check calendar", 0.12,
         {"communicate": 0.05, "teacher": 0.02, "urgent": 0.40,
          "about_class": 0.3, "lookup": 0.8, "write_text": 0.05},
         [DemoAction("OPEN_CALENDAR", Risk.READ, screen="Calendar — Today")]),
    Task("Search web", 0.08,
         {"communicate": 0.05, "teacher": 0.02, "urgent": 0.10,
          "about_class": 0.1, "lookup": 1.0, "write_text": 0.2},
         [DemoAction("OPEN_BROWSER", Risk.READ, screen="Browser — new tab"),
          DemoAction("SEARCH", Risk.READ, screen="Browser — search results")]),
]

QUESTIONS = {
    "communicate": "Is this about communicating with someone?",
    "teacher":     "Are you contacting a teacher?",
    "urgent":      "Does it need to happen in the next few minutes?",
    "about_class": "Is it about one of your classes?",
    "lookup":      "Are you trying to find or look something up?",
    "write_text":  "Will you need to write some text?",
}

TRUE_INTENT = "Email Ms. Smith"
TASKS_BY_NAME = {t.name: t for t in TASKS}

# terminal drawing

W = 62
DIM, BOLD, RESET = "\033[2m", "\033[1m", "\033[0m"
CYAN, GREEN, YELLOW, RED, MAG = ("\033[36m", "\033[32m", "\033[33m",
                                 "\033[31m", "\033[35m")


def _row(text="", color=""):
    text = text[:W]
    body = f"{color}{text}{RESET}" if color else text
    return "│" + body + " " * (W - len(text)) + "│"


def _rule(l="├", r="┤"):
    return l + "─" * W + r


def _wrap(text, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines


def _bar(p, width=18):
    filled = int(round(p * width))
    return "█" * filled + "·" * (width - filled)


def clear():
    sys.stdout.write("\033[H\033[2J")


# the one-bit channel

class Channel:
    """Every read() is one binary activation — the metric under study.

    `eps` is transmission noise (the switch misfires / the classifier
    mis-reads the blink) and sits on top of the user's own answer noise.
    onebitos.channel.read_reliable() consumes .eps to decide how many times
    to re-ask a pivotal bit.
    """

    def __init__(self, eps, ui=None, rng=None, truth=None):
        self.eps = float(eps)
        self.ui = ui
        self.rng = rng or random.Random(0)
        self.truth = truth          # None -> ask a human; set -> simulate
        self.count = 0

    def read(self, query):
        self.count += 1
        bit = self._intended(query)
        if self.rng.random() < self.eps:
            bit ^= 1                # the channel flipped it; nobody is told
        return bit

    # -- where the intended bit comes from ---------------------------------

    def _intended(self, query):
        if self.truth is None:
            return self._from_keyboard(query)
        return self._from_simulated_user(query)

    def _from_keyboard(self, query):
        while True:
            if self.ui:
                self.ui.render(prompt=query.text)
            else:
                print(query.text)
            k = read_key("  [ y = YES ]   [ n = NO ]  > ")
            if k in ("y", "1"):
                return 1
            if k in ("n", "0"):
                return 0
            if k in ("q", "\x03"):
                raise KeyboardInterrupt

    def _from_simulated_user(self, query):
        if self.ui:
            self.ui.render(prompt=query.text, auto=True)
        if query.kind == "propose":
            # the baseline names a whole workflow; the user approves it only
            # if it is in fact the workflow they wanted
            bit = 1 if query.payload == self.truth else 0
        elif query.kind == "confirm":
            # truthful user approves exactly the action their real intent wants
            bit = 1 if query.payload in TASKS_BY_NAME[self.truth].plan_keys else 0
        else:
            t = TASKS_BY_NAME[self.truth].attrs.get(query.payload, 0.0)
            p_yes = HUMAN_NOISE + (1 - 2 * HUMAN_NOISE) * t
            bit = 1 if self.rng.random() < p_yes else 0
        if self.ui:
            self.ui.pause(f"  simulated user: {'YES' if bit else 'NO'}")
        return bit


def read_key(prompt):
    sys.stdout.write(prompt)
    sys.stdout.flush()
    if not sys.stdin.isatty():
        line = sys.stdin.readline()
        return (line.strip()[:1] or "q").lower()
    import termios, tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    print(ch)
    return ch.lower()


# the demo run

class Run:
    """Shared state + screen for one arm (OneBitOS or the baseline)."""

    def __init__(self, arm, eps, rng, simulated, speed=0.9, quiet=False):
        self.arm = arm
        self.eps = eps
        self.speed = speed
        self.quiet = quiet
        self.screen = "Desktop"
        self.history = []
        self.done_keys = set()
        self.reason = ""
        self.finished = None        # (task_name, success)

        # The two noise layers compose into one effective flip rate, which is
        # what the posterior is entitled to assume (onebitos.channel).
        self.eff = compose_bsc(HUMAN_NOISE, eps)
        space = IntentSpace(QUESTIONS, {t.name: t.attrs for t in TASKS})
        prior = {t.name: t.prior for t in TASKS}
        self.engine = AriaEngine(space, noise=self.eff, prior=prior,
                                 policy=QUESTION_POLICY)
        self.space = space
        self.channel = Channel(eps, ui=self,
                               rng=rng,
                               truth=TRUE_INTENT if simulated else None)

    # -- metric -------------------------------------------------------------

    @property
    def activations(self):
        return self.channel.count

    # -- screen -------------------------------------------------------------

    def render(self, prompt=None, auto=False):
        if self.quiet:
            return
        clear()
        out = ["┌" + "─" * W + "┐"]
        title = f" {self.arm}"
        meta = f"noise {self.eps:.0%}   activations: {self.activations} "
        gap = max(1, W - len(title) - len(meta))
        out.append(_row(title + " " * gap + meta, BOLD))
        out.append(_rule())

        out.append(_row(" HIDDEN INTENT (audience only)", DIM))
        out.append(_row(f"   {TRUE_INTENT} — “{LATE}”", DIM))
        out.append(_rule())

        out.append(_row(" GOAL UNCERTAINTY", BOLD))
        for name, p in self.engine.top(len(TASKS)):
            line = f"   {name:<21}{_bar(p)} {p:>5.1%}"
            out.append(_row(line, GREEN if p > 0.5 else ""))
        out.append(_rule())

        out.append(_row(" SCREEN", BOLD))
        out.append(_row(f"   {self.screen}", MAG))
        out.append(_rule())

        out.append(_row(" AGENT", BOLD))
        if prompt:
            out.append(_row(f'   "{prompt}"', CYAN))
            if auto:
                out.append(_row("   (simulated user answering…)", DIM))
            else:
                out.append(_row("       [ y = YES ]        [ n = NO ]"))
        else:
            wrapped = _wrap(self.reason, W - 4)
            out.append(_row(f"   {wrapped[0]}" if wrapped else "   "))
            out.append(_row(f"   {wrapped[1]}" if len(wrapped) > 1 else "   ", DIM))
        out.append(_rule())

        out.append(_row(" HISTORY", BOLD))
        for line, color in self.history[-9:]:
            out.append(_row(f"   {line}", color))
        out.append("└" + "─" * W + "┘")
        print("\n".join(out))

    def pause(self, note=None, factor=1.0):
        if self.quiet:
            return
        if note:
            print(note)
        if self.channel.truth is not None:
            import time
            time.sleep(self.speed * factor)

    def log(self, line, color=""):
        self.history.append((line, color))

    # -- the two things an arm can do --------------------------------------

    def ask(self, attr):
        q = BitQuery(self.space.questions[attr], "question", attr)
        bit = self.channel.read(q)
        answer = "yes" if bit else "no"
        self.engine.observe(attr, answer)
        self.log(f"ASK  {self.space.questions[attr][:34]:<34} → {answer.upper()}",
                 CYAN)
        return answer

    def confirm(self, action, text):
        """A pivotal bit. Over a noisy channel it is decoded by adaptive
        repetition (SPRT) rather than trusted once — one flipped bit here
        would send mail the user refused."""
        q = BitQuery(text, "confirm", action.key())
        bit, reads = read_reliable(self.channel, q, eps=self.eps, target=0.99)
        extra = f"  ({reads} reads over a {self.eps:.0%} channel)" if reads > 1 else ""
        self.log(f"CONFIRM  {action.kind} → {'YES' if bit else 'NO'}{extra}",
                 YELLOW)
        return bit == 1

    def run_action(self, action, why):
        self.screen = action.screen or self.screen
        self.done_keys.add(action.key())
        self.reason = why
        self.log(f"ACT  → {action.label}", GREEN)
        self.render()
        self.pause(factor=1.3)


def pending(task, done_keys):
    for a in task.plan:
        if a.key() not in done_keys:
            return a
    return None


# arm 1: OneBitOS

def run_onebitos(eps, rng, simulated, speed=0.9, quiet=False):
    """Ask / act-shared / act-confident / confirm, decided fresh every step.

    Order matters and encodes the thesis:
      1. an action every likely intent agrees on is free progress -> take it;
      2. an action the risk gate allows at this confidence -> take it;
      3. otherwise, if a question could raise confidence enough to unlock
         autonomy, spend a bit on the question (not on the action);
      4. otherwise the action is one confidence can never unlock (SHARE) ->
         spend the bit on the confirmation itself.
    """
    r = Run("ONEBITOS  act-when-uncertainty-doesn't-matter",
            eps, rng, simulated, speed, quiet)
    while r.activations < MAX_ACTIVATIONS:
        name = r.engine.guess()
        conf = r.engine.confidence()
        task = TASKS_BY_NAME[name]
        nxt = pending(task, r.done_keys)

        if nxt is None:
            r.finished = (name, name == TRUE_INTENT)
            break

        # 1. shared action: uncertainty does not matter yet
        shared = shared_next_action(r.engine, TASKS_BY_NAME, r.done_keys,
                                    mass=SHARED_MASS)
        if shared is not None:
            mass = sum(p for n, p in r.engine.top(len(TASKS))
                       if pending(TASKS_BY_NAME[n], r.done_keys) is not None
                       and pending(TASKS_BY_NAME[n], r.done_keys).key()
                       == shared.key())
            r.run_action(shared, f"{mass:.0%} of remaining probability mass "
                                 f"takes this action next — no bit needed")
            continue

        # 2. confident enough for this risk tier: act without asking
        if nxt.risk in AUTO_THRESHOLD and conf >= AUTO_THRESHOLD[nxt.risk]:
            r.run_action(nxt, f"confidence {conf:.0%} ≥ "
                              f"{AUTO_THRESHOLD[nxt.risk]:.0%} required for "
                              f"{nxt.risk.name} actions")
            continue

        # 3. a question could unlock autonomy: buy information, not permission
        q = r.engine.best_question()
        can_unlock = nxt.risk in AUTO_THRESHOLD
        if (can_unlock and q is not None
                and r.engine.information_gain(q) >= MIN_GAIN_BITS):
            r.reason = (f"{nxt.kind} needs {AUTO_THRESHOLD[nxt.risk]:.0%} "
                        f"confidence; at {conf:.0%} a question is worth more "
                        f"than a permission bit")
            r.ask(q)
            continue

        # 4. external consequence: confidence can't buy it, only the user can
        if r.confirm(nxt, confirm_text(name, nxt)):
            r.run_action(nxt, "user authorised the irreversible step")
            r.finished = (name, name == TRUE_INTENT)
            break
        r.log("user declined — nothing sent", RED)
        i = r.engine.intent_names.index(name)
        r.engine.p[i] *= 0.02
        r.engine.p /= r.engine.p.sum()
    return r


def confirm_text(name, action):
    if action.kind == "SEND":
        body = action.params.get("body", "")
        who = name.replace("Email ", "")
        return f'Send “{body}” to {who}?' if body else f"Send to {who}?"
    return f"OK to {action.label}?"


# arm 2: ask-until-confident (clarification-first)

def run_baseline(eps, rng, simulated, speed=0.9, quiet=False):
    """The policy OneBitOS is arguing against: resolve ALL intent uncertainty
    first, then propose the whole workflow, then execute it.

    It uses the identical posterior and the identical max-information-gain
    question selection. The only difference is that it never acts while
    uncertain — so it can never bank the shared OPEN_GMAIL, and it must pay
    a proposal bit because it commits to a whole plan blind.
    """
    r = Run("BASELINE  ask-until-confident", eps, rng, simulated, speed,
            quiet)
    while r.activations < MAX_ACTIVATIONS:
        conf = r.engine.confidence()
        q = r.engine.best_question()
        if conf >= BASELINE_TAU or q is None \
                or r.engine.information_gain(q) < MIN_GAIN_BITS:
            break
        r.reason = (f"confidence {conf:.0%} < τ={BASELINE_TAU:.0%}: "
                    f"keep asking before doing anything")
        r.ask(q)

    name = r.engine.guess()
    task = TASKS_BY_NAME[name]
    r.reason = "intent resolved — now asking permission for the whole plan"
    # This bit commits an entire workflow blind, so it is pivotal and gets the
    # same SPRT protection OneBitOS gives SEND. Leaving it unprotected would
    # strawman the baseline, and the cost of protecting it is exactly the
    # point: fewer pivotal bits is itself an advantage over a noisy channel.
    propose = BitQuery(f"Should I: {name} — “{LATE}”?", "propose", name)
    bit, reads = read_reliable(r.channel, propose, eps=r.eps, target=0.99)
    extra = f"  ({reads} reads)" if reads > 1 else ""
    r.log(f"PROPOSE  {name} → {'YES' if bit else 'NO'}{extra}",
          YELLOW if bit else RED)
    if bit != 1:
        return r

    for a in task.plan:
        if a.risk >= Risk.SHARE:
            if not r.confirm(a, confirm_text(name, a)):
                r.log("user declined — nothing sent", RED)
                return r
        r.run_action(a, "executing the approved plan")
    r.finished = (name, name == TRUE_INTENT)
    return r


# reporting

def outcome(r):
    if r.finished and r.finished[1]:
        return f"{GREEN}TASK SUCCESS{RESET}"
    if r.finished:
        return f"{RED}WRONG TASK: {r.finished[0]}{RESET}"
    return f"{RED}GAVE UP{RESET}"


def scoreboard(one, base):
    a, b = one.activations, base.activations
    cut = (b - a) / b if b else 0.0
    print()
    print("┌" + "─" * W + "┐")
    print(_row(" RESULT", BOLD))
    print(_rule())
    print(_row(f"   OneBitOS                    {a:>2} binary activations", GREEN))
    print(_row(f"   Ask-until-confident         {b:>2} binary activations"))
    print(_rule())
    print(_row(f"   Reduction                   {cut:>5.0%}", BOLD + GREEN))
    print("└" + "─" * W + "┘")
    print(f"  OneBitOS: {outcome(one)}   |   baseline: {outcome(base)}")
    print(f"  {DIM}Identical prior, identical posterior update, identical"
          f" max-information-gain\n  question selection, identical noise model."
          f" The only difference is that\n  OneBitOS acts while still uncertain"
          f" when every likely intent wants the\n  same next action.{RESET}\n")


def sweep(trials, seed, noises=(0.0, 0.05, 0.10, 0.20)):
    """The overview's primary metric, measured rather than asserted.

    Binary Activations per Successful Task = total bits spent / tasks
    completed correctly. Failures still cost the user their bits, so the
    denominator is successes — a policy cannot look cheap by giving up.
    """
    print(f"\n  {BOLD}Binary activations per SUCCESSFUL task"
          f"{RESET}   ({trials} trials per cell)\n")
    print(f"  {'noise':>6}  {'OneBitOS':>18}  {'ask-until-confident':>21}"
          f"  {'reduction':>10}")
    print("  " + "─" * 62)
    for eps in noises:
        row = {}
        for tag, fn in (("one", run_onebitos), ("base", run_baseline)):
            bits = succ = 0
            for t in range(trials):
                r = fn(eps, random.Random(seed + t), True, 0.0, quiet=True)
                bits += r.activations
                succ += bool(r.finished and r.finished[1])
            row[tag] = (bits / succ if succ else float("inf"),
                        succ / trials)
        (a, sa), (b, sb) = row["one"], row["base"]
        cut = (b - a) / b if b else 0.0
        col = GREEN if cut > 0 else RED
        print(f"  {eps:>5.0%}   {a:>8.2f} ({sa:>4.0%} ok)"
              f"   {b:>10.2f} ({sb:>4.0%} ok)   {col}{cut:>9.0%}{RESET}")
    print(f"\n  {DIM}Success rate is reported alongside because a cheap policy"
          f" that fails is not\n  cheap. Both arms share the prior, the"
          f" posterior update, the question\n  selector and the noise model."
          f"{RESET}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--noise", type=float, default=0.0,
                    help="binary-channel flip rate (0.0 / 0.05 / 0.10 / 0.20)")
    ap.add_argument("--auto", action="store_true",
                    help="simulated user instead of the keyboard")
    ap.add_argument("--compare", action="store_true",
                    help="run the baseline arm too (implies --auto for it)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--speed", type=float, default=0.9,
                    help="seconds to hold each frame in simulated mode")
    ap.add_argument("--trials", type=int, default=0,
                    help="run N silent trials per noise level and report "
                         "binary activations per successful task")
    args = ap.parse_args()

    if args.trials:
        sweep(args.trials, args.seed)
        return

    try:
        one = run_onebitos(args.noise, random.Random(args.seed),
                           args.auto or args.compare, args.speed)
        one.render()
        print(f"  {outcome(one)}  after {BOLD}{one.activations}{RESET} "
              f"binary activations")
        if not args.compare:
            print(f"  {DIM}run with --compare to see the "
                  f"ask-until-confident baseline{RESET}")
            return
        one.pause(factor=1.5)
        base = run_baseline(args.noise, random.Random(args.seed), True,
                            args.speed)
        base.render()
        scoreboard(one, base)
    except KeyboardInterrupt:
        print("\n  stopped.")


if __name__ == "__main__":
    main()
