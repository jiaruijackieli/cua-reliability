"""The EGA episode runner.

Control flow for one episode:

    epoch 0 ──► turn ──► turn ──► ... ──► trigger fires ──► AMNESIA
                                                              │
       ┌──────────────────────────────────────────────────────┘
       ▼
    epoch k: seed = goal + current screen (nothing else)
             reconstruction phase (observation tools only) ──► report_situation
             act phase ──► ... ──► trigger / task_complete
                                         │
                   task_complete ──► amnesic verification epoch ──► accept or keep working
                                                                       │
                   accepted claim ──► its answer (if the task takes one) ──► env.submit

The runner owns all memory decisions; agents only ever see one epoch at a time.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ega.agents.base import Agent
from ega.envs.base import Environment
from ega.epistemic import ViewMemory
from ega.memory import AdaptiveForgetting, EpochState, MemoryPolicy, find_trigger
from ega.prompts import (
    BLOCKED_IN_RECONSTRUCTION, BUDGET_EXHAUSTED, CHECKPOINT, CONTROL_TOOLS, ENV_DONE, HALTED, NO_TOOL_NOTE,
    RECONSTRUCT_ABANDONED_NOTE, UNVERIFIED_CLAIM, RECONSTRUCT_BUDGET_NOTE, REPORT_SITUATION, TASK_COMPLETE, TRUNCATED,
    control_tool_specs, system_prompt,
)
from ega.types import AgentTurn, SituationReport, ToolCall, ToolResult


@dataclass
class RunConfig:
    max_env_steps: int = 150
    max_turns: int = 300
    reconstruction_budget: int = 10  # turns allowed before report_situation is demanded
    max_nudges: int = 3  # consecutive turns without a tool call before giving up
    max_completion_checks: int = 3  # fresh-context re-checks of a completion claim
    recent_turns_kept: int = 24  # turns remembered for the sliding-window baseline
    raise_errors: bool = False  # re-raise agent/env exceptions instead of recording them


@dataclass
class EpisodeResult:
    env: str
    policy: str
    seed: int | None
    success: bool | None
    claimed_complete: bool
    false_completion: bool  # claimed complete (and accepted) but the environment disagrees
    termination: str
    env_steps: int
    turns: int
    epochs: int
    resets: list[dict[str, Any]] = field(default_factory=list)
    report_scores: list[dict[str, Any]] = field(default_factory=list)
    progress: dict[str, Any] = field(default_factory=dict)
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    # For policies that verify completion: did a fresh context confirm the final claim?
    verified: bool | None = None
    # Changes noticed with nothing the agent did to explain them (see ega.epistemic), and
    # the adaptive schedule's final estimates when the policy uses one.
    epistemic: dict[str, Any] = field(default_factory=dict)
    model: str | None = None  # set by the caller that built the agent
    answer: str | None = None  # the accepted claim's answer, for tasks graded on one

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Tracer:
    """Writes a JSONL trace of an episode (screenshots elided)."""

    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self._fh = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = self.path.open("w")

    def log(self, _type: str, **data: Any) -> None:
        if self._fh:
            self._fh.write(json.dumps({"type": _type, "t": time.time(), **data}, default=str) + "\n")
            self._fh.flush()

    def close(self) -> None:
        if self._fh:
            self._fh.close()


def _result_for_log(r: ToolResult) -> dict[str, Any]:
    return {"text": r.text, "is_error": r.is_error, "image": bool(r.image_png_b64),
            "executed": r.executed}


class EpisodeRunner:
    def __init__(self, env: Environment, agent: Agent, policy: MemoryPolicy,
                 config: RunConfig | None = None, trace_path: str | Path | None = None,
                 verbose: bool = False):
        self.env = env
        self.agent = agent
        self.policy = policy
        self.config = config or RunConfig()
        self.tracer = Tracer(trace_path)
        self.verbose = verbose
        self.views = ViewMemory()
        self.surprises: list[dict[str, Any]] = []

    def _say(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    # run

    def run(self, seed: int | None = None) -> EpisodeResult:
        cfg, env, policy = self.config, self.env, self.policy
        start = time.time()
        obs = env.reset(seed)
        policy.begin_episode()
        self.views, self.surprises = ViewMemory(), []
        adaptive = find_trigger(policy.trigger, AdaptiveForgetting)

        specs = env.tool_specs() + control_tool_specs(policy, env.answer_spec)
        self.agent.configure(system_prompt(policy), [s.to_openai() for s in specs], specs)

        res = EpisodeResult(env.name, policy.name, seed, None, False, False, "", 0, 0, 0)
        recent: list[list[tuple[ToolCall, ToolResult]]] = []  # per turn, environment calls only
        last_report: SituationReport | None = None
        completion_checks = 0
        nudges = 0

        def new_epoch(reason: str, summary: str = "") -> EpochState:
            index = res.epochs
            refuted = st.refuted_claims if res.epochs else 0
            s = policy.seed(goal=env.goal, observation=env.observe(), epoch_index=index,
                            reason=reason, summary=summary, recent=list(recent),
                            last_report=last_report)
            self.agent.begin_epoch(s)
            res.epochs += 1
            schedule = adaptive.stats() if adaptive else None
            self.tracer.log("epoch_start", index=index, kind=s.kind, reason=reason,
                            carried=s.carried_text, env_steps=res.env_steps, schedule=schedule)
            self._say(f"--- epoch {index} ({s.kind}; reason: {reason}) ---")
            if schedule:
                self._say(f"    schedule: {schedule}")
            return EpochState(index=index, phase="reconstruct" if s.reconstruct else "act",
                              reason=reason, start_env_steps=res.env_steps, reconstructs=s.reconstruct,
                              refuted_claims=refuted)

        self.tracer.log("episode_start", env=env.name, policy=policy.name, seed=seed, goal=env.goal,
                        env_config=env.config())
        st = new_epoch("start")
        results: list[ToolResult] = []
        note: str | None = None

        try:
            while True:
                if res.env_steps >= cfg.max_env_steps:
                    res.termination = "step_limit"
                    break
                if res.turns >= cfg.max_turns:
                    res.termination = "turn_limit"
                    break

                turn = self.agent.act(results, note)
                res.turns += 1
                st.turns += 1
                if st.phase == "act":
                    st.act_turns += 1
                res.input_tokens += turn.input_tokens
                res.output_tokens += turn.output_tokens
                st.context_tokens = turn.context_tokens

                if turn.stop_reason == "refusal":
                    res.termination = "refusal"
                    self.tracer.log("refusal", turn=res.turns)
                    break

                results, note = [], None
                claimed, errored_turn = False, False
                answer = ""
                halted = False
                truncated = turn.stop_reason == "max_tokens"
                turn_pairs: list[tuple[ToolCall, ToolResult]] = []

                for call in turn.calls:
                    if truncated:
                        # Inputs of a cut-off response may be incomplete: run none of them.
                        r, claim, err = ToolResult(call.id, TRUNCATED, is_error=True), False, False
                    else:
                        r, claim, err = self._handle_call(call, st, res, halted)
                    halted = halted or err
                    errored_turn = errored_turn or err
                    claimed = claimed or claim
                    if claim:
                        answer = str(call.input.get("answer", ""))
                    if call.name == REPORT_SITUATION and not truncated:
                        last_report = SituationReport.from_input(call.input)
                        errored_turn = False  # only act-phase errors count toward triggers
                    results.append(r)
                    if call.name not in CONTROL_TOOLS:
                        turn_pairs.append((call, r))
                if turn_pairs:
                    recent.append(turn_pairs)
                    if len(recent) > cfg.recent_turns_kept:
                        del recent[: len(recent) - cfg.recent_turns_kept]

                self.tracer.log(
                    "turn", turn=res.turns, epoch=st.index, phase=st.phase, text=turn.text,
                    calls=[{"name": c.name, "input": c.input} for c in turn.calls],
                    results=[_result_for_log(r) for r in results],
                    env_steps=res.env_steps, context_tokens=turn.context_tokens,
                )
                if self.verbose and turn.text:
                    self._say(f"  agent: {turn.text[:300]}")

                # Bookkeeping for triggers.
                st.consecutive_error_turns = st.consecutive_error_turns + 1 if errored_turn else 0
                st.error_turns += int(errored_turn)
                st.obs_digests.append(env.observe().digest())
                st.call_sigs.append("|".join(c.signature() for c in turn.calls))

                if env.done:
                    res.termination = "env_done"
                    break

                if truncated and turn.calls:
                    continue
                if not turn.calls:
                    nudges += 1
                    if nudges > cfg.max_nudges:
                        res.termination = "agent_stopped"
                        break
                    note = NO_TOOL_NOTE
                    continue
                nudges = 0

                if claimed:
                    # A claim made by a verification epoch that changed nothing is a
                    # confirmation by an independent, amnesic context: accept it.
                    confirmed = st.reason == "verify_completion" and st.mutations == 0
                    if policy.verify_completion and not confirmed:
                        if completion_checks >= cfg.max_completion_checks:
                            # Fresh contexts kept changing things: never accept unverified.
                            res.termination = UNVERIFIED_CLAIM
                            res.verified = False
                            break
                        completion_checks += 1
                        res.resets.append({"turn": res.turns, "reason": "verify_completion",
                                           "env_steps": res.env_steps})
                        st = new_epoch("verify_completion")
                        results, note = [], None
                        continue
                    res.claimed_complete = True
                    res.termination = "claimed_complete"
                    if policy.verify_completion:
                        res.verified = True
                    if env.answer_spec is not None:
                        # Only now, past any completion check, does the answer reach the grader.
                        res.answer = answer
                        self.tracer.log("submit", answer=answer, env_steps=res.env_steps)
                        env.submit(answer)
                    break

                if st.phase == "reconstruct" and st.turns >= 2 * cfg.reconstruction_budget:
                    st.phase = "act"  # never let a missing report stall the episode
                    note = RECONSTRUCT_ABANDONED_NOTE
                    self.tracer.log("reconstruction_abandoned", epoch=st.index)
                elif st.phase == "reconstruct" and st.turns >= cfg.reconstruction_budget:
                    note = RECONSTRUCT_BUDGET_NOTE

                reason = policy.should_reset(st) if st.phase == "act" else None
                if reason:
                    summary = ""
                    if policy.needs_summary:
                        s_turn = self.agent.summarize(results)
                        res.input_tokens += s_turn.input_tokens
                        res.output_tokens += s_turn.output_tokens
                        summary = s_turn.text
                    res.resets.append({"turn": res.turns, "reason": reason, "env_steps": res.env_steps})
                    st = new_epoch(reason, summary)
                    results, note = [], None
        except Exception as e:  # keep the trace and partial results on API/env failure
            res.termination = f"error: {type(e).__name__}: {e}"
            self.tracer.log("error", error=repr(e))
            if cfg.raise_errors:
                raise
        finally:
            res.success = env.is_success()
            res.false_completion = bool(res.claimed_complete and res.success is False)
            res.progress = env.progress()
            res.epistemic = {
                "surprises": len(self.surprises),
                "live": sum(1 for x in self.surprises if x["live"]),
                "refuted_claims": st.refuted_claims,
                **({"schedule": adaptive.stats()} if adaptive else {}),
            }
            res.seconds = round(time.time() - start, 2)
            self.tracer.log("episode_end", **res.to_dict())
            self.tracer.close()
        return res

    # one call

    def _track_views(self, call: ToolCall, r: ToolResult, st: EpochState, step: int) -> None:
        """Feed change detection. Any non-observation action (even one that only changed
        client-side state, like filling a field) explains later changes in its scope."""
        if not self.env.is_read_only(call):
            self.views.invalidate(self.env.mutation_scope(call))
            return
        view = None if r.is_error else self.env.view(call, r)
        if view is None:
            return
        surprise = self.views.read(*view, epoch=st.index, phase=st.phase, step=step)
        if surprise is not None:
            st.surprises.append(surprise)
            self.surprises.append(surprise.to_dict())
            self.tracer.log("surprise", **surprise.to_dict())
            self._say(f"  [surprise] {surprise.key} changed since step {surprise.seen_step}"
                      f" ({'live' if surprise.live else 'inherited'})")

    def _handle_call(self, call: ToolCall, st: EpochState, res: EpisodeResult,
                     halted: bool) -> tuple[ToolResult, bool, bool]:
        """Returns (result, claimed_complete, errored)."""
        if halted and call.name in (TASK_COMPLETE, CHECKPOINT):
            # Don't accept "done" (or a milestone) in the same turn as a failed action.
            return ToolResult(call.id, HALTED, is_error=True), False, False
        if call.name == REPORT_SITUATION:
            report = SituationReport.from_input(call.input)
            score = self.env.score_report(report, since_step=st.start_env_steps)
            res.report_scores.append({"epoch": st.index, "env_steps": res.env_steps, **score})
            self.tracer.log("situation_report", epoch=st.index, report=report.to_dict(), score=score,
                            truth=self.env.progress())
            st.phase = "act"
            return ToolResult(call.id, "Situation recorded. Reconstruction phase over; all tools "
                                       "are now available."), False, False
        if call.name == CHECKPOINT:
            if st.phase == "reconstruct":  # nothing has been done yet in this epoch
                return ToolResult(call.id, BLOCKED_IN_RECONSTRUCTION, is_error=True), False, False
            st.checkpoint_requested = True
            return ToolResult(call.id, "Checkpoint noted."), False, False
        if call.name == TASK_COMPLETE:
            if st.phase == "reconstruct":
                return ToolResult(call.id, BLOCKED_IN_RECONSTRUCTION, is_error=True), False, False
            return ToolResult(call.id, "Completion noted."), True, False

        if halted:
            return ToolResult(call.id, HALTED, is_error=True), False, False
        if res.env_steps >= self.config.max_env_steps:
            return ToolResult(call.id, BUDGET_EXHAUSTED, is_error=True), False, False
        if self.env.done:
            return ToolResult(call.id, ENV_DONE, is_error=True), False, False
        if st.phase == "reconstruct" and not self.env.is_read_only(call):
            return ToolResult(call.id, BLOCKED_IN_RECONSTRUCTION, is_error=True), False, False

        r = self.env.execute(call)
        r.executed = True
        res.env_steps += 1
        st.env_steps += 1
        if st.phase == "act":
            st.act_env_steps += 1
        mutated = r.mutated if r.mutated is not None else not self.env.is_read_only(call)
        if mutated:
            st.mutations += 1
            if st.reason == "verify_completion" and st.mutations == 1:
                st.refuted_claims += 1  # the claim this epoch is checking was wrong
        self._track_views(call, r, st, res.env_steps)
        for event in self.env.tick(res.env_steps):
            self.tracer.log("env_event", env_steps=res.env_steps, event=event)
            self._say(f"  [env] {event}")
        self._say(f"  {call.name}({json.dumps(call.input)}) -> "
                  f"{'ERROR ' if r.is_error else ''}{(r.text or '[image]').splitlines()[0][:100]}")
        return r, False, r.is_error
