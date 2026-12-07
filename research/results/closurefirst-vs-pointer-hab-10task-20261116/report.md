# closurefirst vs pointer on HealthAdminBench v3, 10 closurefirst, 10 pointer tasks scored

- closurefirst: executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner high), benchmark date line True, prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel
- pointer: executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner max), benchmark date line True, prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| closurefirst | 10 | 91.0% | 5 | 97.0 | 91.2 | 35.2 | 71.9 | 4064 | 29.9 | $0.150 | - | - | 80% | 6 | 33% |
| pointer | 10 | 96.3% | 7 | 62.1 | 41.6 | 42.7 | 61.6 | 3236 | 18.2 | $0.225 | - | - | 0% | 0 | - |

## closurefirst

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | milestones | checkpoints | case files | revisions | chk repairs | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-16 | 0.889 | False | 8/9 | 25 | 40 | 47 | DONE | done | 8 | 2 | 2 | 2 | 0 | 28 | 0 |
| denial-easy-4 | 1.000 | True | 9/9 | 13 | 40 | 38 | DONE | done | 7 | 2 | 3 | 0 | 0 | 14 | 0 |
| denial-hard-8 | 0.400 | False | 4/10 | 35 | 200 | 180 | - | wall_time | 11 | 4 | 1 | 2 | 0 | 16 | 0 |
| denial-medium-19 | 1.000 | True | 9/9 | 15 | 150 | 51 | DONE | done | 7 | 2 | 1 | 2 | 0 | 6 | 0 |
| fax-easy-1 | 1.000 | True | 11/11 | 38 | 70 | 109 | DONE | done | 12 | 4 | 3 | 0 | 0 | 17 | 0 |
| fax-hard-4 | 0.909 | False | 10/11 | 16 | 120 | 127 | DONE | done | 8 | 2 | 3 | 5 | 0 | 16 | 0 |
| emr-easy-19 | 1.000 | True | 4/4 | 23 | 40 | 39 | DONE | done | 9 | 3 | 3 | 0 | 0 | 7 | 0 |
| emr-easy-4 | 1.000 | True | 5/5 | 21 | 40 | 73 | DONE | done | 9 | 3 | 2 | 1 | 0 | 14 | 0 |
| emr-hard-2 | 0.958 | False | 23/24 | 91 | 200 | 182 | - | wall_time | 11 | 4 | 4 | 0 | 16 | 24 | 0 |
| emr-medium-17 | 0.947 | False | 18/19 | 75 | 120 | 123 | DONE | done | 10 | 4 | 2 | 0 | 0 | 12 | 0 |

## pointer

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | milestones | checkpoints | case files | revisions | chk repairs | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-16 | 1.000 | True | 9/9 | 13 | 40 | 17 | DONE | done | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-easy-4 | 0.778 | False | 7/9 | 19 | 40 | 41 | DONE | done | 6 | 0 | 0 | 0 | 0 | 8 | 0 |
| denial-hard-8 | 0.900 | False | 9/10 | 56 | 200 | 130 | DONE | done | 6 | 0 | 0 | 0 | 0 | 14 | 0 |
| denial-medium-19 | 1.000 | True | 9/9 | 15 | 150 | 37 | DONE | done | 5 | 0 | 0 | 0 | 0 | 5 | 0 |
| fax-easy-1 | 1.000 | True | 11/11 | 38 | 70 | 48 | DONE | done | 6 | 0 | 0 | 0 | 0 | 8 | 0 |
| fax-hard-4 | 1.000 | True | 11/11 | 34 | 120 | 103 | DONE | done | 5 | 0 | 0 | 0 | 0 | 4 | 0 |
| emr-easy-19 | 1.000 | True | 4/4 | 24 | 40 | 25 | DONE | done | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-easy-4 | 1.000 | True | 5/5 | 34 | 40 | 42 | DONE | done | 5 | 0 | 0 | 0 | 0 | 7 | 0 |
| emr-hard-2 | 1.000 | True | 24/24 | 117 | 200 | 139 | DONE | done | 6 | 0 | 0 | 0 | 0 | 13 | 0 |
| emr-medium-17 | 0.947 | False | 18/19 | 77 | 120 | 40 | DONE | done | 6 | 0 | 0 | 0 | 0 | 0 | 0 |

## Paired: pointer vs closurefirst (10 tasks)

| task | closurefirst | pointer | diff |
|---|---|---|---|
| denial-easy-16 | 0.889 | 1.000 | +0.111 |
| denial-easy-4 | 1.000 | 0.778 | -0.222 |
| denial-hard-8 | 0.400 | 0.900 | +0.500 |
| denial-medium-19 | 1.000 | 1.000 | +0.000 |
| emr-easy-19 | 1.000 | 1.000 | +0.000 |
| emr-easy-4 | 1.000 | 1.000 | +0.000 |
| emr-hard-2 | 0.958 | 1.000 | +0.042 |
| emr-medium-17 | 0.947 | 0.947 | +0.000 |
| fax-easy-1 | 1.000 | 1.000 | +0.000 |
| fax-hard-4 | 0.909 | 1.000 | +0.091 |

solved only by pointer: 3, only by closurefirst: 1 (exact McNemar p = 0.625); mean score 96.3% vs 91.0%

judge (gpt-5.4 on Bedrock, judge-usage-closurefirst.jsonl): 117 calls, 68k in, 7.9k out tokens (incl. smoke checks)
judge (gpt-5.4 on Bedrock, judge-usage.jsonl): 117 calls, 58k in, 9.0k out tokens (incl. smoke checks)

detection: share of failed/partial episodes the agent flagged itself (FAIL, a plan revision other than a case-file update, or typing during a checkpoint); recovery: solved share of flagged episodes. js = chrome_cdp (page JavaScript) calls.
