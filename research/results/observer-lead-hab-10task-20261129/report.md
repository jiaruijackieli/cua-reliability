# observer-lead on HealthAdminBench v3, 10 observer-lead tasks scored

- observer-lead: executor Qwen3.8-27B, gate/planner global.anthropic.claude-sonnet-5-5 (gate high, planner max), benchmark date line True, prompt general, observation screenshot_only, step cap HAB per task, wall limit 180.0 min, judge bedrock/global.openai.gpt-5.4, 8 tasks in parallel

| arm | tasks | success | solved | min_mean | min_median | steps | exec_calls | exec_in_k | exec_out_k | claude_usd | gpu_usd | usd | detection | flagged | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| observer-lead | 10 | 95.3% | 6 | 56.6 | 55.0 | 50.6 | 60.2 | 3162 | 21.5 | $0.203 | - | - | 0% | 0 | - |

## observer-lead

| task | score | passed | subtasks | steps | cap | min | end | stopped_by | milestones | checkpoints | case files | revisions | chk repairs | js | unknown |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-16 | 1.000 | True | 9/9 | 20 | 40 | 56 | DONE | done | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-easy-4 | 1.000 | True | 9/9 | 23 | 40 | 48 | DONE | done | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-hard-8 | 0.900 | False | 9/10 | 104 | 200 | 133 | DONE | done | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| denial-medium-19 | 1.000 | True | 9/9 | 14 | 150 | 17 | DONE | done | 4 | 0 | 0 | 0 | 0 | 0 | 0 |
| fax-easy-1 | 1.000 | True | 11/11 | 45 | 70 | 54 | DONE | done | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| fax-hard-4 | 0.909 | False | 10/11 | 51 | 120 | 59 | DONE | done | 4 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-easy-19 | 1.000 | True | 4/4 | 23 | 40 | 19 | DONE | done | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-easy-4 | 1.000 | True | 5/5 | 21 | 40 | 21 | DONE | done | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-hard-2 | 0.875 | False | 21/24 | 90 | 200 | 65 | DONE | done | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| emr-medium-17 | 0.842 | False | 16/19 | 115 | 120 | 95 | DONE | done | 7 | 0 | 0 | 0 | 0 | 0 | 0 |

judge (gpt-5.4 on Bedrock, judge-usage-observer-lead.jsonl): 117 calls, 56k in, 9.1k out tokens (incl. smoke checks)

detection: share of failed/partial episodes the agent flagged itself (FAIL, a plan revision other than a case-file update, or typing during a checkpoint); recovery: solved share of flagged episodes. js = chrome_cdp (page JavaScript) calls.
