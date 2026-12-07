#!/usr/bin/env python3
"""OneBitOS — general computer use through one unreliable binary channel.

You communicate the goal, one bit at a time; the system handles the
individual clicks, menus, and typed characters.

    .venv/bin/python onebit.py                    # two-key channel (j/f)
    .venv/bin/python onebit.py --io switch        # single switch: ENTER=1, silence=0
    .venv/bin/python onebit.py --channel-noise 0.1  # simulate a flaky switch
    .venv/bin/python onebit.py --io typed         # legacy keyboard y/n/u mode
    .venv/bin/python onebit.py --dry-run          # decide everything, execute nothing
"""

import argparse

from onebitos import agent, collectors
from onebitos.bitio import BitIO
from onebitos.channel import NoisyChannel, SwitchChannel, TwoKeyChannel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--io", choices=["two-key", "switch", "typed"],
                    default="two-key",
                    help="input channel (default: two-key one-bit channel)")
    ap.add_argument("--switch-window", type=float, default=3.0,
                    help="seconds to activate the switch for YES (--io switch)")
    ap.add_argument("--channel-noise", type=float, default=0.0, metavar="EPS",
                    help="simulate an unreliable channel: flip each bit "
                         "with probability EPS")
    ap.add_argument("--seed", type=int, default=None,
                    help="rng seed for --channel-noise")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the full decision loop but execute no actions")
    ap.add_argument("--no-screen", action="store_true",
                    help="don't read the frontmost app/window title")
    ap.add_argument("--max-questions", type=int, default=None)
    args = ap.parse_args()

    io = None
    if args.io != "typed":
        channel = (SwitchChannel(args.switch_window) if args.io == "switch"
                   else TwoKeyChannel())
        if args.channel_noise > 0.0:
            channel = NoisyChannel(channel, args.channel_noise, args.seed)
            print(f"(simulating an unreliable channel: "
                  f"{args.channel_noise:.0%} of your bits will flip)")
        io = BitIO(channel)
    elif args.channel_noise > 0.0:
        ap.error("--channel-noise needs a one-bit channel (two-key or switch)")

    ctx = collectors.collect(include_screen=not args.no_screen)
    agent.run(io=io, ctx=ctx, dry_run=args.dry_run,
              max_questions=args.max_questions)
    if io is not None:
        print(f"(session used {io.bits_used} bits total)")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nbye")
