# Pointer on OSWorld 2.x (osworld-v2.1), 10 tasks evaluated

executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5, max steps 500, checkpoints [50, 150, 300], task wall-time limit 360 min, judge {'OSWORLD_EVAL_MODEL_PROVIDER': 'bedrock', 'OSWORLD_EVAL_MODEL_NAME': 'claude-sonnet-4-6'}

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pointer | 10 | 61.1% | 3 | 203.0 | 196.0 | 49.7 | 125.5 | 7222 | 134.3 | $0.449 | - | - | 29% | 3 | 33% |

| task | @50 | @150 | @300 | final | steps | min | end | stopped_by | gate | milestones |
|---|---|---|---|---|---|---|---|---|---|---|
| 001 | 0.333 | 0.889 | 1.000 | 1.0 | 158 | 69 | DONE |  | feasible | 5 |
| 004 | 0.733 | 0.733 | 0.733 | 0.7333 | 15 | 178 | DONE |  | feasible | 4 |
| 012 | 1.000 | 1.000 | 1.000 | 1.0 | 10 | 199 | DONE |  | feasible | 4 |
| 022 | 1.000 | 1.000 | 1.000 | 1.0 | 49 | 49 | DONE |  | feasible | 6 |
| 040 | 0.700 | 0.700 | 0.700 | 0.7000000000000001 | 12 | 193 | DONE |  | feasible | 7 |
| 048 | 0.000 | 0.000 | 0.000 | 0.0 | 35 | 360 | WAIT | wall_time | feasible | 4 |
| 054 | - | 0.737 | 0.737 | 0.7366 | 110 | 259 | DONE |  | feasible | 5 |
| 064 | 0.000 | 0.000 | 0.000 | 0.0 | 12 | 363 | import time; time.sleep(180.0);  | wall_time | feasible | 6 |
| 083 | 0.100 | 0.940 | 0.940 | 0.9400000000000001 | 95 | 356 | DONE |  | feasible | 9 |
| 108 | 0.000 | 0.000 | 0.000 | 0.0 | 1 | 4 | FAIL |  | infeasible | 0 |

mean score by step: @50: 43.0% (n=9), @150: 60.0% (n=10), @300: 61.1% (n=10), final: 61.1%
