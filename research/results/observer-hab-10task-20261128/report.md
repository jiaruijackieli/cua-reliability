# observer on HealthAdminBench v3, 10 observer tasks scored

- observer: executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner max), benchmark date line True, prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| observer | 10 | 17.8% | 0 | 164.5 | 181.0 | 43.7 | 56.4 | 2979 | 88.4 | $0.256 | - | - | 0% | 0 | - |

## observer

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | milestones | checkpoints | case files | revisions | chk repairs | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-16 | 0.222 | False | 2/9 | 40 | 40 | 72 | - | step_limit | 7 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-easy-4 | 0.111 | False | 1/9 | 39 | 40 | 180 | - | wall_time | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-hard-8 | 0.200 | False | 2/10 | 34 | 200 | 181 | - | wall_time | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-medium-19 | 0.111 | False | 1/9 | 40 | 150 | 181 | - | wall_time | 4 | 0 | 0 | 0 | 0 | 0 | 0 |
| fax-easy-1 | 0.000 | False | 0/11 | 51 | 70 | 187 | - | wall_time | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| fax-hard-4 | 0.182 | False | 2/11 | 42 | 120 | 180 | - | wall_time | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| fax-hard-4.attempt-1795919784 | - | - | 0/0 | 27 | 120 | 69 | - | error | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-easy-19 | 0.500 | False | 2/4 | 40 | 40 | 44 | - | step_limit | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-easy-4 | 0.200 | False | 1/5 | 30 | 40 | 250 | - | wall_time | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-hard-2 | 0.042 | False | 1/24 | 36 | 200 | 186 | - | wall_time | 7 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-medium-17 | 0.211 | False | 4/19 | 85 | 120 | 184 | - | wall_time | 7 | 0 | 0 | 0 | 0 | 0 | 0 |

judge (gpt-5.4 on Bedrock, judge-usage-observer.jsonl): 117 calls, 32k in, 4.3k out tokens (incl. smoke checks)

detection: share of failed/partial episodes the agent flagged itself (FAIL, a plan revision other than a case-file update, or typing during a checkpoint); recovery: solved share of flagged episodes. js = chrome_cdp (page JavaScript) calls.
