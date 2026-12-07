# closure-multi30-20261026 — partial run (stopped early)

Qwen3.8-27B actor, planner Claude Opus 5.5 (Bedrock, effort medium, 1 graph sample), arms `none` and
`closurefirst` in parallel on host A (g7e.2xlarge), 10 envs each, 50 steps, 90 min timeout.
Ran 01:07:43–01:46 UTC 2026-10-26, stopped manually ~38 min in. Too few tasks for any policy comparison.

## Outcomes
| arm | evaluated | solved | stopped mid-task | real infra error |
|---|---|---|---|---|
| none | 5 | 2 (5990457f, d9b7c649) | 24 (incl. 9 cut by the vLLM kill) | 1 (91190194: VM returned no screenshot at step 23) |
| closurefirst | 3 | 0 (d9b7c649, a82b78bb, d1acdb87) | 21 (incl. 10 cut by the vLLM kill) | 0 |

The `infrastructure_error` statuses ending at ~01:46 are from the stop (httpx connect errors after vLLM was killed),
not real infra failures. Same 5 `none` tasks in baseline-multi30-20261025-fixed: 1/5 solved (now 2/5; run-to-run noise).
Only overlap of both arms: d9b7c649, none 1 vs closurefirst 0.

## Why all 3 closurefirst episodes failed
Every one ended on a model turn with no tool call, which the harness reads as FAIL/DONE:
- d9b7c649 (15 turns): data rows were entered and looked correct; the agent was re-checking cells and emitted prose only → FAIL. It never finished A4 or used `verify`.
- a82b78bb (9 turns): looking for a browser, long prose, no tool call → FAIL.
- d1acdb87 (47 turns): two earlier prose-only turns at step A5 were caught by the completion gate (both `completion_blocks` used on them); the third, during A6, became DONE.

Non-ledger parse failures (no computer_use and no closure_ledger call): closurefirst 5/284 outputs (1.8%) vs none 1/310 (0.3%)
and baseline-1025 2/889 (0.2%); Fisher vs none+baseline p=0.008, vs none alone p=0.11. Hypothesis (unverified): legal
ledger-only turns teach the model that a turn without computer_use is fine. Raw worker logs show 50 "<Error>" lines in
closurefirst, but 45 are ledger-call turns the closure layer handles (benign log noise).

## Closure mechanics
- Ledger ops across all 24 started closurefirst tasks: 37 start_step, 26 finish_step, 8 verify, 2 status. 60/284 outputs (21%) carried a ledger call; 14 ledger-only turns in the 3 finished tasks.
- Error detection: 8/8 verifications passed (0 failed checks) → the rubber-stamp pattern from the Haiku pilot persists. Recovery: completion gate turned 2/3 premature DONE turns into continued work (d1acdb87), but only by accident (they were format errors, not real completion attempts).
- `mutating_actions_in_read_only_step` 6/3/24: the agent's step attribution drifts from the plan.
- ClosureFirst reorder gain: d9b7c649 83→72 (13%), others 0.

## Cost and time
- Opus planner: ~5.2k input / ~1.2k output tokens per task (graph + review call).
- Actor latency median 40 s (none) / 29 s (closurefirst) vs 19.5 s in the 10-25 baseline: 20 concurrent sequences on one GPU (PARALLEL=1) vs 14. Wall-clock per task is not comparable to the baseline.
- Host ~0.65 h × $3.36 + ~20 client VMs × ~0.6 h × $0.1728 ≈ $4.3 EC2, plus Opus.

## Before a rerun
1. Treat prose-only / no-tool-call turns in the closure agent as a re-prompt (like ledger-only turns) instead of FAIL/DONE, or apply the same rule to both arms so the comparison stays fair.
2. Don't let format-error DONEs consume `completion_blocks`.
3. Make the run script's cleanup trap fire on SIGINT/SIGTERM (it didn't on Ctrl-C).
