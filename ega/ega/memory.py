"""Memory policies and amnesia triggers.

A memory policy answers two questions after every agent turn:

1. Should the agent's working context be discarded now?  (`should_reset`)
2. What, if anything, crosses into the next context?      (`seed`)

EGA's answer to (2) is "only the immutable goal and whatever the environment
shows". The baselines carry progressively more internal state across the
boundary, which is what lets errors persist.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal

from ega.epistemic import Surprise
from ega.types import Observation, SituationReport, ToolCall, ToolResult

SeedKind = Literal["fresh", "amnesia", "summary", "window"]


@dataclass
class EpochState:
    """Runner-maintained statistics about the current context epoch."""

    index: int
    phase: Literal["reconstruct", "act"] = "act"
    reason: str = "start"  # why this epoch began
    start_env_steps: int = 0  # episode-level environment steps when this epoch began
    turns: int = 0  # all turns in this epoch
    act_turns: int = 0  # turns since reconstruction finished
    env_steps: int = 0
    act_env_steps: int = 0  # environment actions since reconstruction finished
    mutations: int = 0  # state-changing environment actions this epoch
    consecutive_error_turns: int = 0
    error_turns: int = 0  # turns with a failed act-phase action
    reconstructs: bool = False  # this epoch opened with a reconstruction phase
    surprises: list[Surprise] = field(default_factory=list)  # changes noticed this epoch
    # Episode total of completion claims a fresh verification context refuted by having
    # to change something (cumulative, so it survives the epoch it happened in).
    refuted_claims: int = 0
    obs_digests: list[str] = field(default_factory=list)
    call_sigs: list[str] = field(default_factory=list)
    context_tokens: int = 0
    checkpoint_requested: bool = False


@dataclass
class EpochSeed:
    """Everything a policy is given at the start of a context epoch."""

    kind: SeedKind
    goal: str
    observation: Observation
    epoch_index: int
    reason: str = "start"
    reconstruct: bool = False
    carried_text: str = ""  # summary, rendered recent turns, or an unverified hint
    carried_turns: list[tuple[ToolCall, ToolResult]] = field(default_factory=list)


# triggers


class Trigger:
    name = "trigger"

    def check(self, st: EpochState) -> str | None:
        raise NotImplementedError

    def reset(self) -> None:
        """Forget anything learned in a previous episode."""


@dataclass
class EveryN(Trigger):
    """Forget after n turns of acting (the core periodic-amnesia schedule)."""

    n: int
    name = "interval"

    def check(self, st: EpochState) -> str | None:
        return f"interval({self.n})" if st.act_turns >= self.n else None


@dataclass
class EveryNActions(Trigger):
    """Forget after n environment actions of acting.

    Unlike `EveryN`, this is insensitive to how many calls an agent batches per turn,
    so epochs have comparable length across agents.
    """

    n: int
    name = "actions"

    def check(self, st: EpochState) -> str | None:
        return f"actions({self.n})" if st.act_env_steps >= self.n else None


@dataclass
class OnError(Trigger):
    """Forget after k consecutive turns containing a failed action."""

    k: int = 2
    name = "error"

    def check(self, st: EpochState) -> str | None:
        return f"errors({self.k})" if st.consecutive_error_turns >= self.k else None


@dataclass
class OnStall(Trigger):
    """Forget when the agent appears stuck: unchanged screen or repeated actions."""

    window: int = 4
    name = "stall"

    def check(self, st: EpochState) -> str | None:
        w = self.window
        if st.act_turns < w:
            return None
        if len(st.obs_digests) >= w and len(set(st.obs_digests[-w:])) == 1:
            return f"stall:screen_unchanged({w})"
        if len(st.call_sigs) >= w and len(set(st.call_sigs[-w:])) == 1:
            return f"stall:repeated_action({w})"
        return None


@dataclass
class OnContextTokens(Trigger):
    limit: int = 60_000
    name = "context"

    def check(self, st: EpochState) -> str | None:
        return f"context>{self.limit}" if st.context_tokens > self.limit else None


@dataclass
class OnCheckpoint(Trigger):
    """Forget when the agent declares a milestone via the `checkpoint` tool."""

    name = "checkpoint"

    def check(self, st: EpochState) -> str | None:
        return "checkpoint" if st.checkpoint_requested else None


@dataclass
class AdaptiveForgetting(Trigger):
    """Adaptive Epistemic Forgetting (AEF): forget when the expected cost of acting on
    stale beliefs has grown to the cost of re-grounding them.

    Model. A context's beliefs go stale at an unknown rate `lam` per environment step
    (others change the world, views lag, the agent misreads). A belief that went stale
    u steps after the context was grounded has misled it for a - u steps by belief age
    a, so the expected stale-belief load at age a is lam * a and the accumulated
    *epistemic debt* is D(a) = cost * lam * a(a+1)/2, in actions. Forgetting clears the
    debt but costs a reconstruction of R actions. Forgetting when D reaches R is the
    age-replacement rule; for constant lam it gives epochs of about
    sqrt(2R / (cost * lam)) acting steps: volatile worlds get short epochs, stable
    worlds long ones, and expensive reconstructions happen less often.

    Adaptation. Neither lam nor R is known in advance, so both are learned online:

    * lam has a Gamma(alpha, beta) prior (mean alpha / beta, worth beta steps of
      evidence). Each surprise the runner detects counts as one stale belief and each
      turn with a failed action as `error_weight`, over the episode's environment
      steps. Surprises found during reconstruction are stale beliefs a forgotten
      context would have kept acting on - the payoff of forgetting - and they raise
      lam. A completion claim the fresh verification context refutes (it had to change
      something) exposes the agent's own errors - misreads, confabulated progress -
      which no view change shows, and counts `refuted_weight`. Reconstructions that
      find nothing changed let lam decay, so epochs lengthen.
    * R is an exponential moving average of the measured reconstruction cost.
    * A live surprise in the act phase - the current context has just seen the world
      contradict a view it had read - is direct evidence its other beliefs may be
      stale too, and adds `surprise_jump` * R to the debt.

    The agent is told nothing about any of this: only the schedule changes.
    """

    cost: float = 1.0  # actions wasted per step a stale belief is acted on
    alpha: float = 1.0
    beta: float = 50.0
    recon_prior: float = 6.0  # reconstruction cost assumed before any is measured
    recon_ema: float = 0.5
    error_weight: float = 0.5
    refuted_weight: float = 1.0
    surprise_jump: float = 0.5
    min_act_steps: int = 2
    max_act_steps: int | None = None
    name = "adaptive"

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.evidence = 0.0  # weighted stale beliefs detected this episode
        self.exposure = 0  # environment steps this episode
        self.recon_cost = self.recon_prior
        self.debt = 0.0
        self._epoch: int | None = None
        self._age = 0
        self._seen_surprises = 0
        self._seen_errors = 0
        self._seen_refuted = 0

    @property
    def rate(self) -> float:
        """Posterior mean of the staleness rate, per environment step."""
        return (self.alpha + self.evidence) / (self.beta + self.exposure)

    def optimal_epoch(self) -> float:
        """Acting steps per epoch the rule converges to at the current estimates."""
        return math.sqrt(2 * self.recon_cost / (self.cost * self.rate))

    def stats(self) -> dict[str, Any]:
        return {"rate": round(self.rate, 4), "recon_cost": round(self.recon_cost, 2),
                "evidence": self.evidence, "exposure": self.exposure, "debt": round(self.debt, 2),
                "optimal_epoch": round(self.optimal_epoch(), 1)}

    def check(self, st: EpochState) -> str | None:
        if st.index != self._epoch:
            self._epoch, self.debt, self._age = st.index, 0.0, 0
            self._seen_surprises = self._seen_errors = 0
            if st.reconstructs:
                observed = max(1, st.env_steps - st.act_env_steps)
                self.recon_cost += self.recon_ema * (observed - self.recon_cost)

        self.exposure = st.start_env_steps + st.env_steps
        for s in st.surprises[self._seen_surprises:]:
            self.evidence += 1
            if s.live and s.phase == "act":
                self.debt += self.surprise_jump * self.recon_cost
        self._seen_surprises = len(st.surprises)
        self.evidence += self.error_weight * (st.error_turns - self._seen_errors)
        self._seen_errors = st.error_turns
        self.evidence += self.refuted_weight * (st.refuted_claims - self._seen_refuted)
        self._seen_refuted = st.refuted_claims

        a0, a1 = self._age, st.act_env_steps
        self.debt += self.cost * self.rate * (a1 * (a1 + 1) - a0 * (a0 + 1)) / 2
        self._age = a1

        if a1 < self.min_act_steps:
            return None
        if self.debt >= self.recon_cost:
            return f"adaptive(debt={self.debt:.1f}>=R={self.recon_cost:.1f},rate={self.rate:.3f})"
        if self.max_act_steps is not None and a1 >= self.max_act_steps:
            return f"adaptive(max_act_steps={self.max_act_steps})"
        return None


@dataclass
class AnyOf(Trigger):
    triggers: list[Trigger]
    min_act_turns: int = 1  # avoid thrashing right after a reconstruction
    name = "any"

    def reset(self) -> None:
        for t in self.triggers:
            t.reset()

    def check(self, st: EpochState) -> str | None:
        if st.act_turns < self.min_act_turns:
            return None
        for t in self.triggers:
            reason = t.check(st)
            if reason:
                return reason
        return None


def parse_triggers(spec: str) -> AnyOf:
    """Parse e.g. "interval:8,actions:20,error:2,stall:4,context:50000,checkpoint,adaptive".

    `adaptive:C` is Adaptive Epistemic Forgetting with stale-belief cost C (default 1).
    """
    out: list[Trigger] = []
    for part in filter(None, (p.strip() for p in spec.split(","))):
        name, _, arg = part.partition(":")
        if name == "interval":
            out.append(EveryN(int(arg or 8)))
        elif name == "actions":
            out.append(EveryNActions(int(arg or 20)))
        elif name == "error":
            out.append(OnError(int(arg or 2)))
        elif name == "stall":
            out.append(OnStall(int(arg or 4)))
        elif name == "context":
            out.append(OnContextTokens(int(arg or 60_000)))
        elif name == "checkpoint":
            out.append(OnCheckpoint())
        elif name == "adaptive":
            out.append(AdaptiveForgetting(cost=float(arg or 1.0)))
        else:
            raise ValueError(f"unknown trigger {name!r}")
    return AnyOf(out)


def adaptive_triggers(spec: str) -> AnyOf:
    """The triggers in `spec` with the fixed schedule (`interval`, `actions`) replaced by
    Adaptive Epistemic Forgetting. Error, stall, context and checkpoint triggers stay."""
    parsed = parse_triggers(spec).triggers
    adaptive = [t for t in parsed if isinstance(t, AdaptiveForgetting)] or [AdaptiveForgetting()]
    # AEF goes first: AnyOf stops at the first trigger that fires, and AEF must see
    # every turn to keep its evidence complete.
    rest = [t for t in parsed if not isinstance(t, (EveryN, EveryNActions, AdaptiveForgetting))]
    return AnyOf(adaptive + rest)


def find_trigger(trigger: Trigger | None, cls: type[Trigger]) -> Trigger | None:
    if isinstance(trigger, cls):
        return trigger
    if isinstance(trigger, AnyOf):
        return next((t for t in (find_trigger(s, cls) for s in trigger.triggers) if t), None)
    return None


# policies


class MemoryPolicy:
    name = "base"
    reconstruct = False  # start every epoch with a read-only reconstruction phase
    needs_summary = False  # ask the agent for a handoff summary before resetting
    verify_completion = False  # re-check completion claims with a fresh context
    offers_checkpoint = False
    trigger: Trigger | None = None

    def begin_episode(self) -> None:
        if self.trigger is not None:
            self.trigger.reset()

    def should_reset(self, st: EpochState) -> str | None:
        return None

    def seed(self, *, goal: str, observation: Observation, epoch_index: int, reason: str,
             summary: str = "", recent: list[list[tuple[ToolCall, ToolResult]]] | None = None,
             last_report: SituationReport | None = None) -> EpochSeed:
        return EpochSeed("fresh", goal, observation, epoch_index, reason)


class FullHistory(MemoryPolicy):
    """Baseline: one ever-growing context. Every belief persists."""

    name = "full"


class SlidingWindow(MemoryPolicy):
    """Baseline: keep only the last k turns (re-seeded every k turns, so k..2k visible).

    A turn is one model response with all of its tool calls and their results.
    """

    def __init__(self, k: int = 6):
        self.k = k
        self.name = f"window{k}"

    def should_reset(self, st: EpochState) -> str | None:
        return f"window({self.k})" if st.turns >= self.k else None

    def seed(self, *, goal, observation, epoch_index, reason, summary="", recent=None,
             last_report=None) -> EpochSeed:
        if epoch_index == 0:
            return EpochSeed("fresh", goal, observation, epoch_index, reason)
        pairs = [pair for turn in (recent or [])[-self.k:] for pair in turn]
        return EpochSeed("window", goal, observation, epoch_index, reason,
                         carried_text=render_turns(pairs), carried_turns=pairs)


class SummaryCarryover(MemoryPolicy):
    """Baseline: forget on the same schedule as EGA but carry a self-written summary.

    This isolates the variable EGA removes: the summary is the agent's *belief*
    about progress, so any error in it survives the reset.
    """

    needs_summary = True

    def __init__(self, trigger: Trigger):
        self.trigger = trigger
        self.name = "summary"
        self.offers_checkpoint = _has_checkpoint(trigger)

    def should_reset(self, st: EpochState) -> str | None:
        return self.trigger.check(st)

    def seed(self, *, goal, observation, epoch_index, reason, summary="", recent=None,
             last_report=None) -> EpochSeed:
        if epoch_index == 0:
            return EpochSeed("fresh", goal, observation, epoch_index, reason)
        return EpochSeed("summary", goal, observation, epoch_index, reason, carried_text=summary)


class EGA(MemoryPolicy):
    """Environment-Grounded Amnesia.

    * On every trigger the context is discarded; only the goal survives.
    * Every epoch opens with a read-only reconstruction phase that must end in a
      grounded situation report.
    * Completion claims are re-verified by a fresh, amnesic context.

    `hint="unverified_report"` is an ablation that also passes the previous
    situation report forward, explicitly marked as untrusted.
    """

    reconstruct = True
    verify_completion = True

    def __init__(self, trigger: Trigger, hint: Literal["none", "unverified_report"] = "none",
                 verify_completion: bool = True):
        self.trigger = trigger
        self.hint = hint
        self.verify_completion = verify_completion
        self.offers_checkpoint = _has_checkpoint(trigger)
        self.name = "ega" + ("+hint" if hint != "none" else "") + ("" if verify_completion else "-noverify")

    def should_reset(self, st: EpochState) -> str | None:
        return self.trigger.check(st)

    def seed(self, *, goal, observation, epoch_index, reason, summary="", recent=None,
             last_report=None) -> EpochSeed:
        carried = ""
        # Verification epochs never get the hint: they must check independently.
        if (self.hint == "unverified_report" and last_report is not None
                and reason != "verify_completion"):
            carried = (
                "UNVERIFIED NOTE from a previous session (may be wrong or stale - "
                "confirm everything against the environment):\n"
                + "\n".join(f"- done? {c.get('item', '')}" for c in last_report.completed)
                + "\n" + "\n".join(f"- todo? {r}" for r in last_report.remaining)
            )
        return EpochSeed("amnesia", goal, observation, epoch_index, reason,
                         reconstruct=True, carried_text=carried)


def _has_checkpoint(trigger: Trigger) -> bool:
    return find_trigger(trigger, OnCheckpoint) is not None


def render_turns(turns: list[tuple[ToolCall, ToolResult]], max_chars: int = 800) -> str:
    lines = []
    for call, res in turns:
        body = res.text if res.text else ("[screenshot]" if res.image_png_b64 else "")
        if len(body) > max_chars:
            body = body[:max_chars] + " ...[truncated]"
        flag = " (ERROR)" if res.is_error else ""
        lines.append(f"> {call.name}({call.input}){flag}\n{body}")
    return "\n\n".join(lines)


def make_policy(name: str, triggers: str = "interval:8,error:2,stall:4",
                window: int = 6) -> MemoryPolicy:
    if name == "full":
        return FullHistory()
    if name == "window":
        return SlidingWindow(window)
    if name == "summary":
        return SummaryCarryover(parse_triggers(triggers))
    if name == "ega":
        return EGA(parse_triggers(triggers))
    if name == "ega+hint":
        return EGA(parse_triggers(triggers), hint="unverified_report")
    if name == "ega-noverify":
        return EGA(parse_triggers(triggers), verify_completion=False)
    if name in ("aef", "aef-noverify"):
        # EGA on the adaptive schedule: same amnesia, reconstruction and verification.
        policy = EGA(adaptive_triggers(triggers), verify_completion=name == "aef")
        policy.name = name
        return policy
    raise ValueError(f"unknown memory policy {name!r}")
