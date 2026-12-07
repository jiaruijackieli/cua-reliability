# closurefirst-multi30-20261102: tuned closurefirst on the Pointer harness

Arm: Pointer harness (feasibility gate, knowledge bank, Qwen3.8-27B executor with upstream prompts and tools) with
Pointer's milestone planner replaced by constraint closure planning (`pointer_harness/closure_planner.py`, Claude
Sonnet 5.5, effort high). Same 30 pilot_multi30 tasks, host type (g7e.2xlarge, host A alone), 8 desktops, shared
queue, 50-step limit as `pointer-multi30-20261027` (Pointer, Sonnet 5.5 planner at max effort).
Run 2026-11-03 06:09-08:07 UTC (1.96 host-h), 30/30 evaluated, 0 infrastructure errors; host A stopped itself.

## Tuning before the run (no multi30 task was used)
- Dev set: 12 OSWorld tasks outside pilot_multi30, not proxy-tagged (8 multi_apps + calc, impress, thunderbird, os):
  `scripts/closure_plan_audit.py` -> `testing_results/closure-plan-audit-20261102/`. Graph generation: ClosureBench.
- Stage 1: Pointer-style outcome milestones + grader-oriented constraints with code checks (MILESTONE_PLANNER_PROMPT).
- Stage 2: derived constraints inherit their sources' writers. ClosureBench D P/R/F1 .93/.95/.94 -> .85/.99/.91,
  complete writers .91 -> .97, premature closures 0 -> 0 (the 8 scenarios are dev and eval set at once).
- Ordering: exact optimum, ties toward the planner order; constraint-free actions keep their planner position.
- Rendering: consecutive checks merged into one "Checkpoint" milestone; checks read files with code once saved.
- Dev audit: 13.5 -> 6.25 milestones/task, 6 -> 2 checkpoints, 0.75 -> 0.08 click-level actions, ~9 s, $0.02/task.

## Results (report.local.md)
| arm | tasks | success | solved | min mean | steps | Claude $/task | GPU $/task |
|---|---|---|---|---|---|---|---|
| closurefirst (this run) | 30 | 85.9% | 22 | 22.4 | 10.3 | 0.093 | 0.22 |
| pointer, Sonnet 5.5 (10-27) | 30 | 89.1% | 23 | 31.8 | 15.2 | 0.186 | 0.28 |
| baseline 27B (10-25, fixed) | 23 | 64.6% | 13 | 19.2 | 28.3 | 0 | - |

McNemar (solved = score 1): vs pointer 1 vs 2, p = 1.0; vs baseline 4 vs 0, p = 0.125. Error detection / recovery:
1 flagged episode (the gate's correct FAIL on 6d72aad6), as in the pointer run.

Differences from pointer-Sonnet:
- 82e3c869 won (pointer-Sonnet 0 at the step limit; pointer-Opus 1).
- c7c1e4c3 lost (pointer-Sonnet 1, pointer-Opus 0: flaky across runs).
- 69acbb55 lost (both pointer runs 1): the plan said "create or choose the Python environment (conda or venv)"; the
  executor built a working venv, but the grader runs the system `python -c "from InstructorEmbedding import
  INSTRUCTOR"`. A plan-content miss, not an ordering one. Not fixed: that would be tuning on the test set.

Reading: on these 30 tasks success is statistically indistinguishable from Pointer's planner (-3.2 pts, 1 task),
at 30% less wall-clock per task, 32% fewer environment steps and half the Claude cost.
