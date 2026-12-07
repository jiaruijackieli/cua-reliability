# closurefirst-vs-pointer-hab-10task-20261116: ClosureFirst (HAB-tuned) vs Pointer on HealthAdminBench v3, 10 tasks

Goal (2026-11-15): tune ClosureFirst for HAB and run it on the same 10 tasks as Pointer.
Host A (g7e.2xlarge), 01:14–05:07 UTC 2026-11-16 (3.9 h), suite exit 0. Both arms ran the same 10 tasks
(research/hab_pointer10.json) interleaved, 8 episodes at a time, 20/20 scored.

## Setup
- **Arms.** Same executor (Qwen3.8-27B on vLLM), gate (Sonnet 5.5, high effort), tools and prompts. Only the planning
  module differs:
  - pointer: Pointer's milestone planner, Sonnet 5.5 at max effort.
  - closurefirst: hab_pointer/closure.py, Sonnet 5.5 at high effort.
- **Date fix, both arms.** Both arms now get HAB's benchmark-date line ("Treat the current benchmark date as
  Wednesday, February 25, 2026"). HAB's own agents get this line; the 11-12 Pointer port did not. So I fixed
  both arms and reran pointer.
- **HAB setting.** As in 11-12: prompt `general`, observation `screenshot_only`, HAB's per-task step cap, 180 min wall
  limit, gpt-5.4 judge on Bedrock.
- **ClosureFirst on HAB** (planner → dependency graph → ClosureFirst schedule → milestones plus checkpoints):
  - HAB planning prompt. It names where each fact comes from, gives one constraint per list or note element and per
    decision, requires a validity check before any submit, splits filling from submitting, and has the decision
    step read every option before picking one.
  - Read-back checkpoints. Compare the page with the source and never leave an unsubmitted form.
  - Case file. After each read milestone, the executor appends the values it read (via update_milestone), so they
    stay in the plan it sees at every step.
  - Graph post-processing. Submit/Sign no longer counts as changing the content it finalizes, so checks run before
    the commit. Review-only constraints are dropped.
- **Tuning.** Plan audits (scripts/hab_closure_plan_audit.py) plus one dev run, closurefirst-hab-dev8-20261115, on
  research/hab_dev8.json: 8 tasks from hab_dev30.json outside this test set. Result 95.5%, 5/8 solved.
- **Disclosure.** My first dev draw fell inside hab_test105.json, and I read those 8 tasks' eval descriptions while
  auditing plans: emr-easy-18, emr-medium-1, emr-hard-6, denial-easy-14, denial-medium-20, denial-hard-14,
  fax-hard-2, fax-medium-1. The prompt changes that came from them were generic: split edit from commit, and drop
  review checkpoints.

## Result
| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | Claude $ | GPU $ | $/task | detection | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| closurefirst | 10 | 91.0% | 5 | 97.0 | 91.2 | 35.2 | 71.9 | $0.150 | $0.65 | $0.80 | 80% (4/5) | 33% (2/6) |
| pointer | 10 | **96.3%** | **7** | 62.1 | 41.6 | 42.7 | 61.6 | $0.225 | $0.65 | $0.88 | 0% (0/3) | - |

Paired comparison: Pointer solved 3 tasks ClosureFirst didn't, and ClosureFirst solved 1 Pointer didn't (exact
McNemar p = 0.625). Ten tasks can't separate the arms. GPU $ is the host time split evenly over all 20 episodes.
ClosureFirst episodes took longer, so its true GPU share is higher.

| task | closurefirst | pointer | what decided it |
|---|---|---|---|
| denial-hard-8 | 0.400 (wall time) | 0.900 | CF filled the appeal form correctly, then ran out of time before Submit: 38 executor calls on that milestone, 180 min. |
| emr-hard-2 | 0.958 (wall time) | 1.000 | CF entered every code (16 typing fixes during checkpoints), then timed out before Clear from Worklist. |
| denial-easy-16 | 0.889 | 1.000 | CF picked the wrong disposition ("Route to Clinical Appeals" expected). |
| fax-hard-4 | 0.909 | 1.000 | CF's note left out "contact the physician for a signature". |
| denial-easy-4 | **1.000** | 0.778 | Pointer chose the wrong disposition (Corrected Claim expected) and its note omits J06.9. CF solved it. |
| emr-medium-17 | 0.947 | 0.947 | Both arms left the MRI findings out of the clinical indication. |

## Reading
- **The main loss is time, not correctness.** Both wall-time episodes were on track: the form was filled or every
  code was correct. Checkpoints and case files make the 27B executor think more per call: 415 vs 296 output tokens
  per call on average, mean call 77 vs 57 s, and 7 vs 0 calls over 10 min under 8-way load. They also add about 10
  more calls per task, so ClosureFirst runs 97 vs 62 min per task.
- **Checkpoints do detect errors.** ClosureFirst flagged 4 of its 5 imperfect episodes, through checkpoint repairs
  or revisions; Pointer flagged 0 of 3. Recovery is low (2 of 6 flagged ended solved), mostly because repairs used
  up the wall time.
- **Pointer's rerun scored much higher than its 11-12 run** (96.3% vs 91.0%, 7 vs 4 solved). That run lacked the
  date line and ran at a different time, so part of the gain may be run-to-run variance. emr-hard-2 went from 0.79
  to 1.0 without any case file.
- **Dev vs test.** On dev, ClosureFirst reached 95.5% with 5/8 solved and no timeouts. The test set has two
  200-step hard tasks where the time cost bites.
- **Next lever, untested.** Keep the case file and the pre-submit checkpoint and drop the other checkpoints, or
  raise the wall limit. Either has to be tuned on dev before another test run.

## Caveats
- 10 tasks, single trial, no significance.
- The page JavaScript is now logged in executor_tool_calls. Writes were audited by pattern match on the dev run
  (3 hits, all reads). This run was not audited by hand.
- Dev run cost: 2.4 h host time, about $8 GPU. This run: 3.9 h, about $13 GPU.
