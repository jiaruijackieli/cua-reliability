"""OneBitOS: general computer use through one unreliable binary channel.

The user communicates the goal one noisy bit at a time (channel.py); the
system handles the clicks, menus, and typed characters.

Pipeline: collect local context -> generate task hypotheses -> Bayesian
question loop (intent_engine) over the bit channel (bitio.py) with an
ask-versus-act policy -> risk-gated action execution with verification ->
personalization from confirmed sessions. See agent.py for the main loop.
"""
