#!/usr/bin/env python3
"""OneBitOS Pilot — full computer control through one unreliable binary channel.

The base `onebit.py` infers a goal from a fixed hypothesis bank and executes
DRAFT-ceiling primitives. The pilot goes all the way: Claude proposes concrete
goals from your machine's context, you pick one *one bit at a time*, confirm it
reliably, and Claude then operates the mouse and keyboard to carry it out —
with every irreversible commit (send / submit / delete / purchase) blocked
behind a reliable one-bit confirmation.

    export ANTHROPIC_API_KEY=sk-ant-...
    .venv/bin/python pilot.py                     # two-key channel (j/f)
    .venv/bin/python pilot.py --io switch         # single switch: ENTER=1, silence=0
    .venv/bin/python pilot.py --channel-noise 0.1 # simulate a flaky switch
    .venv/bin/python pilot.py --dry-run           # plan + narrow, never touch the OS
    .venv/bin/python pilot.py --confirm-every     # a bit before EVERY action

Needs macOS Accessibility + Screen-Recording permission for your terminal to
actually move the mouse and capture the screen; without them it plans and
reports but can't act.
"""

import argparse

from onebitos import agent, collectors, pilot
from onebitos.bitio import BitIO
from onebitos.channel import NoisyChannel, SwitchChannel, TwoKeyChannel
from onebitos.hypotheses import generate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--io", choices=["two-key", "switch", "typed"],
                    default="two-key",
                    help="input channel (default: two-key one-bit channel)")
    ap.add_argument("--switch-window", type=float, default=3.0,
                    help="seconds to activate the switch for YES (--io switch)")
    ap.add_argument("--channel-noise", type=float, default=0.0, metavar="EPS",
                    help="simulate an unreliable channel: flip each bit with "
                         "probability EPS")
    ap.add_argument("--seed", type=int, default=None,
                    help="rng seed for --channel-noise")
    ap.add_argument("--dry-run", action="store_true",
                    help="propose goals and narrow via bits, but never touch "
                         "the mouse/keyboard")
    ap.add_argument("--confirm-every", action="store_true",
                    help="require a reliable confirmation bit before EVERY "
                         "action, not just irreversible ones")
    ap.add_argument("--no-screen", action="store_true",
                    help="don't read the frontmost app/window title for context")
    ap.add_argument("--goals", type=int, default=6,
                    help="how many candidate goals to propose")
    ap.add_argument("--max-steps", type=int, default=40,
                    help="max computer-use actions per goal")
    ap.add_argument("--api-key", default=None,
                    help="Anthropic API key (else ANTHROPIC_API_KEY env)")
    args = ap.parse_args()

    if args.io == "typed":
        io = agent.ConsoleIO()
    else:
        channel = (SwitchChannel(args.switch_window) if args.io == "switch"
                   else TwoKeyChannel())
        if args.channel_noise > 0.0:
            channel = NoisyChannel(channel, args.channel_noise, args.seed)
            print(f"(simulating an unreliable channel: "
                  f"{args.channel_noise:.0%} of your bits will flip)")
        io = BitIO(channel)

    ctx = collectors.collect(include_screen=not args.no_screen)
    # Seed Claude's goal proposal with the built-in hypotheses too, so the
    # detected calendar/file/email tasks are always in the running.
    extra = [h.name for h in generate(ctx) if not h.null]

    goal, status = pilot.run(
        io, ctx, api_key=args.api_key, dry_run=args.dry_run,
        n_goals=args.goals, max_steps=args.max_steps,
        confirm_every=args.confirm_every, extra_goals=extra)

    if isinstance(io, BitIO):
        print(f"(session used {io.bits_used} bits total)")
    if goal:
        print(f"[{status}] {goal}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nbye")
