| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pointer | 5 | 59.8% | 2 | 36.6 | 32.7 | 27.4 | 50.8 | 1927 | 26.2 | $0.540 | - | - | 0% | 0 | - |

### pointer: Pointer details

| task | score | steps | gate | milestones (final) | decision | executor calls | tool calls | code share | phantom | compactions |
|---|---|---|---|---|---|---|---|---|---|---|
| 5990457f | 0.0 | 31 | feasible | 4/4 | DONE | 60 | 62 | 36% | 0 | 0 |
| 67890eb6 | 1.0 | 22 | feasible | 3/3 | DONE | 40 | 40 | 19% | 0 | 0 |
| 91190194 | 1.0 | 27 | feasible | 4/4 | DONE | 38 | 38 | 7% | 0 | 0 |
| bb83cab4 | 0.988009592326139 | 7 | feasible | 4/4 | DONE | 28 | 34 | 71% | 0 | 0 |
| d1acdb87 | 0.0 | 50 | feasible | 1/3 | - | 88 | 101 | 19% | 0 | 0 |

code share: run_python/run_bash/write_file/install/background among state-changing calls (the rest are GUI). phantom: calls to tools that do not exist.

min: per-task wall-clock minutes. exec_*: executor LLM calls and tokens (k) per task. claude_usd: gate + planner (or closure planner) at first-party Opus 5.5 rates. gpu_usd: run host-hours x $3.36/h shared over the run's tasks. detection: flagged share of failed/partial episodes; recovery: solved share of flagged episodes.
