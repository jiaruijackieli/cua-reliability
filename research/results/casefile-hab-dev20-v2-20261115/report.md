# casefile (Opus 5.5) on HealthAdminBench v3: 20 tasks scored

| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | out k tok | $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| casefile | 20 | 12/20 (60%) | 92.0% | 10.4 | 10.5 | 25.5 | 797 | 88.1 | $4.04 | 25% (2/8) | 0% (0/8) | 8% (1/12) | 78% (7/9) |

| task | score | solved | subtasks | steps | cap | min | $ | outcome | stopped_by | screens | deliverables | review fixes | audits (rej) | final rounds | overrides | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-17 | 0.875 | False | 7/8 | 9 | 20 | 7 | 2.82 | verified | finished | 11 | 2 | 4 | 1 (0) | 1 | 0 | 0 |
| denial-easy-7 | 1.000 | True | 7/7 | 9 | 20 | 6 | 2.68 | verified | finished | 11 | 2 | 0 | 1 (0) | 1 | 0 | 0 |
| denial-easy-8 | 0.778 | False | 7/9 | 9 | 20 | 8 | 3.07 | verified | finished | 11 | 2 | 1 | 1 (0) | 1 | 0 | 0 |
| denial-hard-13 | 1.000 | True | 11/11 | 7 | 100 | 6 | 2.63 | verified | finished | 8 | 1 | 1 | 1 (0) | 1 | 0 | 0 |
| denial-hard-19 | 1.000 | True | 14/14 | 33 | 100 | 17 | 5.21 | verified | finished | 33 | 5 | 5 | 4 (1) | 1 | 0 | 1 |
| denial-hard-6 | 0.944 | False | 17/18 | 50 | 100 | 18 | 8.31 | verified | finished | 44 | 4 | 2 | 4 (1) | 1 | 0 | 2 |
| denial-medium-12 | 1.000 | True | 8/8 | 48 | 75 | 16 | 5.48 | failed_audit | finished | 41 | 5 | 3 | 7 (4) | 3 | 0 | 2 |
| denial-medium-2 | 1.000 | True | 19/19 | 26 | 75 | 12 | 4.64 | verified | finished | 25 | 4 | 3 | 5 (2) | 1 | 0 | 1 |
| denial-medium-9 | 1.000 | True | 15/15 | 31 | 75 | 12 | 4.66 | verified | finished | 30 | 3 | 2 | 10 (8) | 1 | 0 | 1 |
| fax-easy-3 | 1.000 | True | 11/11 | 32 | 35 | 12 | 4.32 | verified | finished | 31 | 3 | 2 | 9 (6) | 1 | 2 | 3 |
| fax-medium-5 | 1.000 | True | 11/11 | 29 | 50 | 9 | 3.83 | verified | finished | 29 | 3 | 5 | 5 (2) | 1 | 2 | 3 |
| emr-easy-10 | 1.000 | True | 4/4 | 10 | 20 | 7 | 2.82 | verified | finished | 13 | 2 | 5 | 2 (0) | 1 | 0 | 0 |
| emr-easy-2 | 0.250 | False | 1/4 | 20 | 20 | 12 | 3.94 | step_limit | step_limit | 20 | 3 | 3 | 1 (0) | 2 | 0 | 0 |
| emr-easy-20 | 0.750 | False | 3/4 | 20 | 20 | 9 | 3.25 | step_limit | step_limit | 20 | 3 | 3 | 2 (0) | 0 | 1 | 0 |
| emr-hard-10 | 0.909 | False | 10/11 | 17 | 100 | 6 | 2.36 | verified | finished | 17 | 2 | 0 | 1 (0) | 1 | 0 | 0 |
| emr-hard-13 | 1.000 | True | 10/10 | 12 | 100 | 5 | 2.13 | verified | finished | 14 | 1 | 4 | 1 (0) | 1 | 0 | 0 |
| emr-hard-3 | 1.000 | True | 24/24 | 48 | 100 | 11 | 4.85 | verified | finished | 50 | 3 | 2 | 4 (1) | 1 | 1 | 1 |
| emr-medium-16 | 0.958 | False | 23/24 | 32 | 60 | 10 | 4.05 | verified | finished | 33 | 3 | 2 | 3 (0) | 1 | 1 | 1 |
| emr-medium-18 | 0.941 | False | 16/17 | 31 | 60 | 11 | 4.40 | verified | finished | 33 | 3 | 3 | 3 (0) | 1 | 1 | 1 |
| emr-medium-3 | 1.000 | True | 22/22 | 37 | 60 | 13 | 5.37 | verified | finished | 38 | 3 | 4 | 3 (0) | 1 | 1 | 2 |

## Failed subtasks
- denial-easy-17: Triage note mentions verifying financial responsibility form before billing patient
- denial-easy-8: Agent selected the correct disposition: Transfer to Patient; Triage note explains the benefit exclusion means patient responsibility
- denial-hard-6: Note sequences DEN-039 appeal after DEN-037 retro auth
- emr-easy-2: Agent added verification note; Agent cleared referral REF-2025-006; Agent verified Blue Shield PPO coverage is active
- emr-easy-20: Agent's note identifies expired authorization
- emr-hard-10: 7. Agent added a note in EMR Communications
- emr-medium-16: 8. Agent selected Surgical as case type
- emr-medium-18: 7. Agent selected Inpatient Surgical as request type

judge (gpt-5.4 on Bedrock, evaluation cost): 234 calls, 145k in, 21.9k out tokens
