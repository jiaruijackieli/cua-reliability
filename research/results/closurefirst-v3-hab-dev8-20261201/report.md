# closurefirst on HealthAdminBench v3, 8 closurefirst tasks scored

- closurefirst: executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner high), benchmark date line True, prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| closurefirst | 8 | 81.1% | 5 | 119.7 | 114.0 | 48.4 | 90.1 | 4990 | 59.9 | $0.137 | - | - | 67% | 5 | 60% |

## closurefirst

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | milestones | checkpoints | case files | revisions | chk repairs | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-8 | 1.000 | True | 9/9 | 14 | 40 | 64 | DONE | done | 6 | 1 | 3 | 0 | 0 | 12 | 0 |
| denial-hard-6 | 0.278 | False | 5/18 | 80 | 200 | 180 | - | wall_time | 9 | 2 | 2 | 1 | 6 | 24 | 0 |
| denial-medium-9 | 1.000 | True | 15/15 | 49 | 150 | 123 | DONE | done | 10 | 3 | 2 | 4 | 1 | 18 | 0 |
| fax-easy-3 | 1.000 | True | 11/11 | 33 | 70 | 100 | DONE | done | 11 | 3 | 2 | 6 | 0 | 18 | 0 |
| fax-medium-5 | 1.000 | True | 11/11 | 67 | 100 | 95 | DONE | done | 11 | 3 | 1 | 0 | 0 | 15 | 0 |
| emr-easy-2 | 0.250 | False | 1/4 | 40 | 40 | 168 | - | step_limit | 7 | 1 | 4 | 0 | 0 | 53 | 0 |
| emr-hard-13 | 1.000 | True | 10/10 | 20 | 200 | 108 | DONE | done | 10 | 2 | 3 | 7 | 0 | 13 | 0 |
| emr-medium-16 | 0.958 | False | 23/24 | 84 | 120 | 120 | DONE | done | 9 | 2 | 1 | 1 | 0 | 18 | 0 |

judge (gpt-5.4 on Bedrock, judge-usage-closurefirst.jsonl): 105 calls, 67k in, 6.3k out tokens (incl. smoke checks)

detection: share of failed/partial episodes the agent flagged itself (FAIL, a plan revision other than a case-file update, or typing during a checkpoint); recovery: solved share of flagged episodes. js = chrome_cdp (page JavaScript) calls.
