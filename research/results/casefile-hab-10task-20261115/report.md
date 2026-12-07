# casefile (Opus 5.5) on HealthAdminBench v3: 10 tasks scored

| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | out k tok | $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| casefile | 10 | 9/10 (90%) | 99.0% | 7.7 | 7.2 | 25.5 | 710 | 64.6 | $3.29 | 100% (1/1) | 0% (0/1) | 11% (1/9) | 83% (5/6) |

| task | score | solved | subtasks | steps | cap | min | $ | outcome | stopped_by | screens | deliverables | audits (rej) | final rounds | overrides | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-16 | 1.000 | True | 9/9 | 12 | 20 | 6 | 2.51 | verified | finished | 13 | 2 | 1 (0) | 1 | 0 | 0 |
| denial-easy-4 | 1.000 | True | 9/9 | 15 | 20 | 6 | 2.74 | verified | finished | 18 | 1 | 2 (0) | 2 | 0 | 0 |
| denial-hard-8 | 0.900 | False | 9/10 | 25 | 100 | 10 | 4.54 | verified | finished | 25 | 2 | 3 (1) | 1 | 0 | 1 |
| denial-medium-19 | 1.000 | True | 9/9 | 22 | 75 | 7 | 2.95 | failed_audit | finished | 24 | 1 | 2 (0) | 3 | 0 | 0 |
| fax-easy-1 | 1.000 | True | 11/11 | 35 | 35 | 9 | 3.42 | step_limit | step_limit | 33 | 3 | 5 (2) | 1 | 2 | 5 |
| fax-hard-4 | 1.000 | True | 11/11 | 29 | 60 | 6 | 2.92 | verified | finished | 30 | 1 | 1 (0) | 1 | 0 | 1 |
| emr-easy-19 | 1.000 | True | 4/4 | 15 | 20 | 5 | 2.06 | verified | finished | 17 | 1 | 1 (0) | 1 | 0 | 0 |
| emr-easy-4 | 1.000 | True | 5/5 | 20 | 20 | 8 | 3.03 | verified | finished | 22 | 3 | 2 (0) | 1 | 0 | 1 |
| emr-hard-2 | 1.000 | True | 24/24 | 44 | 100 | 11 | 4.48 | verified | finished | 45 | 4 | 5 (1) | 1 | 0 | 1 |
| emr-medium-17 | 1.000 | True | 19/19 | 38 | 60 | 11 | 4.24 | verified | finished | 39 | 4 | 5 (1) | 1 | 0 | 1 |

## Failed subtasks
- denial-hard-8: Appeal rationale references CO-50, claim details, and clinical documentation

judge (gpt-5.4 on Bedrock, evaluation cost): 117 calls, 84k in, 9.0k out tokens
