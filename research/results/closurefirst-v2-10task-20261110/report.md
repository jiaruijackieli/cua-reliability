# closurefirst on OSWorld 2.x (osworld-v2.1), 10 tasks evaluated

executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5, max steps 500, checkpoints [50, 150, 300], task wall-time limit 360 min, judge {'OSWORLD_EVAL_MODEL_PROVIDER': 'bedrock', 'OSWORLD_EVAL_MODEL_NAME': 'claude-sonnet-4-6'}

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| closurefirst | 10 | 63.6% | 4 | 198.0 | 183.8 | 56.4 | 145.4 | 8566 | 130.7 | $0.302 | - | - | 17% | 1 | 0% |

| task | @50 | @150 | @300 | final | steps | min | end | stopped_by | gate | milestones |
|---|---|---|---|---|---|---|---|---|---|---|
| 001 | 0.333 | 1.000 | 1.000 | 1.0 | 119 | 119 | DONE |  | feasible | 7 |
| 004 | 0.611 | 0.611 | 0.611 | 0.6111 | 17 | 207 | DONE |  | feasible | 8 |
| 012 | 1.000 | 1.000 | 1.000 | 1.0 | 7 | 117 | DONE |  | feasible | 6 |
| 022 | 0.000 | 0.950 | 1.000 | 1.0 | 153 | 187 | DONE |  | feasible | 9 |
| 040 | 0.700 | 0.700 | 0.700 | 0.7000000000000001 | 14 | 180 | DONE |  | feasible | 8 |
| 048 | 0.000 | 0.083 | 0.083 | 0.08333333333333333 | 66 | 360 | import time; time.sleep(2.0);  | wall_time | feasible | 6 |
| 054 | - | 0.967 | 0.967 | 0.967 | 57 | 96 | DONE |  | feasible | 7 |
| 064 | 0.000 | 0.000 | 0.000 | 0.0 | 13 | 360 | import time; time.sleep(120.0);  | wall_time | feasible | 9 |
| 083 | 0.240 | 1.000 | 1.000 | 1.0 | 117 | 346 | DONE |  | feasible | 14 |
| 108 | 0.000 | 0.000 | 0.000 | 0.0 | 1 | 8 | FAIL |  | infeasible | 0 |

mean score by step: @50: 32.0% (n=9), @150: 63.1% (n=10), @300: 63.6% (n=10), final: 63.6%
