# closurefirst on HealthAdminBench v3, 8 closurefirst tasks scored

- closurefirst: executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner high), benchmark date line True, prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| closurefirst | 8 | 95.5% | 5 | 92.7 | 97.8 | 35.8 | 75.1 | 4256 | 39.1 | $0.158 | - | - | 0% | 3 | 100% |

## closurefirst

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | milestones | checkpoints | case files | revisions | chk repairs | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-8 | 0.778 | False | 7/9 | 17 | 40 | 140 | DONE | done | 8 | 2 | 4 | 0 | 0 | 18 | 0 |
| denial-hard-6 | 0.944 | False | 17/18 | 52 | 200 | 112 | DONE | done | 12 | 4 | 4 | 0 | 0 | 23 | 0 |
| denial-medium-9 | 1.000 | True | 15/15 | 31 | 150 | 110 | DONE | done | 12 | 5 | 3 | 2 | 0 | 14 | 0 |
| fax-easy-3 | 1.000 | True | 11/11 | 31 | 70 | 88 | DONE | done | 12 | 4 | 3 | 0 | 0 | 11 | 0 |
| fax-medium-5 | 1.000 | True | 11/11 | 39 | 100 | 107 | DONE | done | 11 | 4 | 2 | 1 | 0 | 22 | 0 |
| emr-easy-2 | 1.000 | True | 4/4 | 32 | 40 | 67 | DONE | done | 8 | 2 | 4 | 0 | 0 | 15 | 0 |
| emr-hard-13 | 1.000 | True | 10/10 | 22 | 200 | 50 | DONE | done | 10 | 3 | 3 | 4 | 0 | 9 | 0 |
| emr-medium-16 | 0.917 | False | 22/24 | 62 | 120 | 67 | DONE | done | 11 | 4 | 2 | 0 | 0 | 8 | 0 |

judge (gpt-5.4 on Bedrock, judge-usage-closurefirst.jsonl): 105 calls, 56k in, 9.4k out tokens (incl. smoke checks)

detection: share of failed/partial episodes the agent flagged itself (FAIL, a plan revision other than a case-file update, or typing during a checkpoint); recovery: solved share of flagged episodes. js = chrome_cdp (page JavaScript) calls.
