# closure-5task-20261026

Qwen3.8-27B actor (vLLM, host A g7e.2xlarge), planner Claude Opus 5.5 (Bedrock, effort medium, 1 graph sample),
`none` vs `closurefirst` in parallel, 10 envs each, 50 steps, 90 min timeout. Tasks = first 5 of task_order.json
(longest first, not chosen by result). Ran 02:07–03:27 UTC 2026-10-26, exit 0, 10/10 evaluated, 0 infra errors.
First run with the format re-ask fix (osworld_baseline FORMAT_RETRIES=2) and finish-only completion gate.

## Results
| task | 10-25 baseline | none | closurefirst |
|---|---|---|---|
| 91190194 GIMP crop | 1 | **1** (32 steps) | 0 (50) |
| 5990457f Scholar → xlsx | 0 | 0 (50) | 0 (50) |
| bb83cab4 Impress → docx | 0.88 | 0 (50) | 0 (50) |
| 67890eb6 ACL awards → xlsx | 0 | 0 (50) | **1** |
| d1acdb87 HK restaurants → xlsx | 0 | 0 (50) | 0 (50) |
| **total** | 1.88 | **1** | **1** |

| metric | none | closurefirst |
|---|---|---|
| success | 1/5 | 1/5 |
| mean minutes/task | 25.8 | 48.7 |
| actor LLM calls | 232 | 270 (27 ledger-only turns, not env steps) |
| actor tokens in / out | 4.33M / 67k | 8.72M / 198k |
| Opus planner tokens/task | – | ~5.1k in / ~1.1k out |
| format re-asks | 0 | 0 |
| verifications (failed) | – | 2 (0) |
| completion-gate blocks | – | 0 |

Error detection rate: 0 (no failed check; only 2 verifications in 5 tasks). Recovery: n/a.
Paired: closurefirst +1 (67890eb6) / −1 (91190194); nothing significant at n=5.

## Why tasks failed (all 9 failures hit the 50-step limit)
- **5990457f (both)**: Google Scholar answered "unusual traffic" to the AWS desktop (proxy off; dataimpulse creds are placeholders). ~45 steps of retries. Intermittent (solved by `none` on 10-26 01:xx). The checker also reads Scholar. Environment-limited task.
- **d1acdb87 (both)**: all 5 restaurants' details gathered correctly, then re-searched (none 7 steps, closurefirst 17), and out of steps while typing into the sheet (none one cell per step).
- **67890eb6 (none)**: found all 4 papers, re-confirmed each on ACL Wiki + Anthology, out of steps before writing. closurefirst solved it (row per step).
- **bb83cab4 (none)**: terminal/Python route; keystrokes went to Impress dialogs/Find bar, pip/apt detours, never confirmed the file. **(closurefirst)**: copied Outline view into Writer, then inspected every slide for extra text boxes, deleted the paste to restart at the end, never saved.
- **91190194 (closurefirst)**: plan step "read dimensions" done via GIMP dialogs; Canvas Size chain-link and crop-tool Enter fights, undo/redo; never exported. `none` did the same GUI crop in 32 steps.

## Takeaways
- The format fix had nothing to do this run (0 re-asks), and no episode ended early.
- The binding constraint is the 50-step budget plus the model re-checking information it already has; ledger verification itself is barely used (2 checks in 5 tasks).
- closurefirst costs ~2x wall-clock and actor tokens (longer prompt with plan + ledger replies, more thinking) for no success gain here.
- Before a larger run: decide on 5990457f (needs a working proxy or exclusion) and consider max_steps 100 for both arms.
