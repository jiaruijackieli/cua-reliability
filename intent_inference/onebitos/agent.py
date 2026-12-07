"""OneBitOS agent main loop.

collect context (B) -> generate hypotheses (B) -> Bayesian one-bit question
loop (C) with ask-versus-act (E) -> risk-gated (G) execution with
verification & retry (F) -> record for personalization (H).

The loop talks to the world through an IO object (ask_yes_no / ask_text /
say), so the same agent runs interactively (onebit.py) or fully scripted
(tests.py) with dry-run actions.
"""

import time

from intent_engine.aria import AriaEngine

from . import collectors
from .channel import compose_bsc
from .hypotheses import build_space, generate
from .personalize import Personalization
from .policy import decide
from .safety import Gate, plan_gate


class ConsoleIO:
    def say(self, text):
        print(text)

    def ask_yes_no(self, prompt):
        while True:
            raw = input(f"{prompt} [y/n/u] > ").strip().lower()
            if raw in ("y", "yes"):
                return "yes"
            if raw in ("n", "no"):
                return "no"
            if raw in ("u", "unsure"):
                return "unsure"
            print("  please answer y, n, or u")

    def ask_text(self, prompt):
        return input(f"{prompt} > ").strip()


def _confirm(io, prompt):
    """Pivotal (plan-gating) yes/no. IO objects with a `confirm` method get
    to decode it reliably (BitIO uses SPRT repetition over a noisy channel);
    everyone else falls back to a plain question."""
    fn = getattr(io, "confirm", None)
    return fn(prompt) if fn else io.ask_yes_no(prompt)


def _fill_runtime_params(action, io):
    """Some actions need free-text input at execution time (e.g. the web
    search query). The text comes from the USER — never from collected
    context — so it cannot be injected by the environment."""
    if action.kind == "web_search" and not action.params.get("query"):
        action.params["query"] = io.ask_text("What should I search for?")


def _execute_plan(hyp, io, confidence, done_keys, dry_run):
    """Gate (G), execute, verify, retry (F).

    Returns True/False for executed success/failure, or None if the gate
    stopped the plan before anything ran (denied, or the user said no)."""
    g = plan_gate(hyp.plan, confidence)
    if g is Gate.DENY:
        io.say("that plan includes an action I'm not allowed to perform.")
        return None
    if g is Gate.CONFIRM:
        if _confirm(io, f"OK to do this: {hyp.plan_summary()}?") != "yes":
            io.say("cancelled — nothing was executed.")
            return None
    all_ok = True
    for action in hyp.plan:
        key = (action.kind, tuple(sorted(action.params.items())))
        if key in done_keys:
            continue
        _fill_runtime_params(action, io)
        ok, note = action.execute_verified(dry_run=dry_run)
        io.say(("  ✓ " if ok else "  ✗ ") + note)
        done_keys.add(key)
        all_ok = all_ok and ok
    return all_ok


def run(io=None, ctx=None, dry_run=False, history_path="default",
        max_questions=None, noise=None):
    """history_path: "default" -> data/agent_history.json; None -> in-memory
    only (no persistence); any other value -> that path."""
    io = io or ConsoleIO()
    if history_path == "default":
        pers = Personalization()
    else:
        pers = Personalization(history_path=history_path)

    ctx = ctx or collectors.collect()
    hyps = generate(ctx, pers.sessions)
    hyps_by_name = {h.name: h for h in hyps}
    space, prior = build_space(hyps)

    if noise is None:
        truth_by_kind = {h.kind: h.attrs for h in hyps}
        noise = pers.noise_rates(
            lambda kind, q: truth_by_kind.get(kind, {}).get(q))
    # One-bit channel: transmission flips and human answer noise are two
    # cascaded BSCs, fold them into a single effective likelihood so
    # ordinary questions need no repetition coding (spec A).
    ch_eps = getattr(io, "channel_eps", 0.0)
    if ch_eps > 0.0 and getattr(io, "fold", False):
        fp, fn = noise if isinstance(noise, tuple) else (noise, noise)
        noise = (compose_bsc(fp, ch_eps), compose_bsc(fn, ch_eps))
    engine = AriaEngine(space, noise=noise, prior=prior)

    budget = max_questions or pers.question_budget()
    io.say(f"context: {ctx['hour_bucket']} {ctx['day_type']}"
           + (f" | screen: {ctx['frontmost_app']}" if ctx.get("frontmost_app") else "")
           + f" | {len(hyps) - 1} candidate tasks"
           + f" | noise model fp={noise[0]:.2f} fn={noise[1]:.2f}"
           if isinstance(noise, tuple) else "")

    qa, asked, done_keys = [], 0, set()
    answer_times = []
    result = None
    while True:
        d = decide(engine, hyps_by_name, asked, budget, done_keys)

        if d.verb == "ask":
            t0 = time.monotonic()
            ans = io.ask_yes_no(d.question and space.questions[d.question])
            answer_times.append(time.monotonic() - t0)
            engine.observe(d.question, ans)
            qa.append((d.question, ans))
            asked += 1

        elif d.verb == "shared_act":
            ok, note = d.action.execute_verified(dry_run=dry_run)
            done_keys.add((d.action.kind, tuple(sorted(d.action.params.items()))))
            io.say(f"  (getting a head start) {'✓' if ok else '✗'} {note}")

        elif d.verb == "propose":
            h = d.hypothesis
            ans = io.ask_yes_no(f"Should I: {h.name}?")
            asked += 1
            if ans == "yes":
                success = _execute_plan(h, io, engine.confidence(),
                                        done_keys, dry_run)
                if success is not None:  # something actually ran
                    result = (h, success)
                    break
                # gate stopped it: the (reliable) "no" at the confirm
                # outranks the (raw, possibly flipped) "yes" at the propose
                #, fall through and treat this as a rejection.
            # rejection is strong evidence against this hypothesis
            i = engine.intent_names.index(h.name)
            engine.p[i] *= 0.02
            engine.p /= engine.p.sum()
            if asked >= budget + 2:
                io.say("I couldn't pin down the task — sorry.")
                break

        else:  # give_up
            io.say("I couldn't figure out what you need — nothing was done.")
            break

    if result is not None:
        h, success = result
        io.say(f"done: {h.name}" if success
               else f"attempted “{h.name}” but something failed — see above.")
        if not dry_run:  # dry runs don't teach: nothing really happened
            avg_t = (sum(answer_times) / len(answer_times)
                     if answer_times else None)
            pers.record(collectors.context_tokens(ctx), h, qa, avg_t)
    return result
