# pointer on HealthAdminBench v3, 10 tasks scored

executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner max), prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pointer | 10 | 91.0% | 4 | 60.9 | 65.4 | 39.2 | 62.5 | 3151 | 26.1 | $0.208 | - | - | 0% | 1 | 100% |

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | gate | milestones | revisions | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-16 | 0.889 | False | 8/9 | 16 | 40 | 59 | DONE | done | feasible | 6 | 0 | 9 | 0 |
| denial-easy-4 | 0.667 | False | 6/9 | 17 | 40 | 48 | DONE | done | feasible | 7 | 0 | 0 | 0 |
| denial-hard-8 | 0.900 | False | 9/10 | 52 | 200 | 76 | DONE | done | feasible | 6 | 0 | 12 | 0 |
| denial-medium-19 | 1.000 | True | 9/9 | 7 | 150 | 23 | DONE | done | feasible | 4 | 0 | 9 | 0 |
| fax-easy-1 | 1.000 | True | 11/11 | 42 | 70 | 78 | DONE | done | feasible | 6 | 0 | 10 | 0 |
| fax-hard-4 | 0.909 | False | 10/11 | 37 | 120 | 69 | DONE | done | feasible | 5 | 0 | 1 | 0 |
| emr-easy-19 | 1.000 | True | 4/4 | 27 | 40 | 63 | DONE | done | feasible | 5 | 2 | 0 | 0 |
| emr-easy-4 | 1.000 | True | 5/5 | 19 | 40 | 11 | DONE | done | feasible | 5 | 0 | 4 | 0 |
| emr-hard-2 | 0.792 | False | 19/24 | 76 | 200 | 68 | DONE | done | feasible | 6 | 0 | 0 | 0 |
| emr-medium-17 | 0.947 | False | 18/19 | 99 | 120 | 114 | DONE | done | feasible | 7 | 0 | 40 | 0 |

judge (gpt-5.4 on Bedrock): 117 calls, 59k in, 8.8k out tokens (all tasks, incl. smoke checks)

detection: share of failed/partial episodes the agent flagged itself (FAIL, or a revised plan); recovery: solved share of flagged episodes. js = chrome_cdp (page JavaScript) calls.
