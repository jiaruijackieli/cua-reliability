# casefile (Opus 5.5) on HealthAdminBench v3: 4 tasks scored

| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | out k tok | $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| casefile | 4 | 3/4 (75%) | 98.5% | 9.5 | 10.4 | 25.2 | 713 | 83.3 | $3.87 | 100% (1/1) | 0% (0/1) | 0% (0/3) | 0% (0/1) |

| task | score | solved | subtasks | steps | cap | min | $ | outcome | stopped_by | screens | deliverables | review fixes | audits (rej) | final rounds | overrides | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| emr-easy-2 | 1.000 | True | 4/4 | 15 | 20 | 11 | 3.97 | verified | finished | 16 | 3 | 6 | 2 (0) | 1 | 0 | 0 |
| emr-hard-10 | 1.000 | True | 11/11 | 20 | 100 | 5 | 2.67 | verified | finished | 20 | 2 | 0 | 1 (0) | 1 | 0 | 0 |
| emr-medium-16 | 1.000 | True | 24/24 | 33 | 60 | 10 | 4.00 | verified | finished | 33 | 3 | 6 | 3 (0) | 1 | 1 | 1 |
| emr-medium-18 | 0.941 | False | 16/17 | 33 | 60 | 12 | 4.83 | verified | finished | 36 | 3 | 3 | 4 (1) | 1 | 1 | 1 |

## Failed subtasks
- emr-medium-18: 7. Agent selected Inpatient Surgical as request type

judge (gpt-5.4 on Bedrock, evaluation cost): 27 calls, 13k in, 1.9k out tokens
