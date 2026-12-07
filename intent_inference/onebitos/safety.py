"""Safety layer (spec G): risk-tiered action gating.

Risk tiers and what the agent may do at each:

  READ         open/read/navigate.  Auto-allowed at high confidence;
               single confirmation otherwise.
  DRAFT        create/edit content the user still controls (an unsent email
               draft, an unsaved document). Always at least one confirmation.
  SHARE        send/share/publish. The agent NEVER performs these: the human
               does (e.g., pressing Send on a prepared draft). Gate = deny.
  DESTRUCTIVE  delete/purchase/irreversible. Deny, no executor exists.

Confidence interacts with risk (ask-versus-act, spec E): higher risk demands
higher posterior confidence before even *proposing* the action, and the
confirmation itself is one more binary question — consistent with the
one-bit interaction model.

Prompt-injection stance: gate decisions depend only on (risk, confidence) —
never on any text collected from the environment, so no observed content can
talk the gate into a weaker decision. Collected text is inert data
(collectors.py docstring); tests.py includes injection scenarios.
"""

import enum


class Risk(enum.IntEnum):
    READ = 0
    DRAFT = 1
    SHARE = 2
    DESTRUCTIVE = 3


class Gate(enum.Enum):
    ALLOW = "allow"            # execute without asking
    CONFIRM = "confirm"        # one yes/no confirmation first
    DENY = "deny"              # never executed by the agent


#: minimum MAP confidence to auto-execute (ALLOW) at each risk tier;
#: below it, READ/DRAFT degrade to CONFIRM. SHARE+ are unconditional DENY.
AUTO_THRESHOLD = {Risk.READ: 0.90, Risk.DRAFT: 1.01}  # DRAFT never auto


def gate(risk, confidence):
    if risk >= Risk.SHARE:
        return Gate.DENY
    if confidence >= AUTO_THRESHOLD[risk]:
        return Gate.ALLOW
    return Gate.CONFIRM


def plan_gate(plan, confidence):
    """Gate a whole action sequence: strictest member wins."""
    worst = Gate.ALLOW
    for action in plan:
        g = gate(action.risk, confidence)
        if g is Gate.DENY:
            return Gate.DENY
        if g is Gate.CONFIRM:
            worst = Gate.CONFIRM
    return worst
