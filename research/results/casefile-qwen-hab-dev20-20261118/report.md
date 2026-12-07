# casefile (planner Opus 5.5, open roles Qwen3.8-27B) on HealthAdminBench v3: 19 tasks scored

open-model calls/task 41.4, unusable answers (re-asked) 7; GPU $/task 1.82

| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | out k tok | Claude $/task | GPU $/task | total $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| casefile | 19 | 12/19 (63%) | 85.8% | 125.0 | 128.8 | 26.5 | 0 | 0.0 | $0.00 | $1.82 | $1.82 | 57% (4/7) | 0% (0/7) | 0% (0/12) | 50% (4/8) |

| task | score | solved | subtasks | steps | cap | min | $ | outcome | stopped_by | screens | deliverables | review fixes | audits (rej) | final rounds | overrides | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-17 | 1.000 | True | 8/8 | 9 | 20 | 66 | 0.00 | verified | finished | 9 | 2 | 0 | 1 (0) | 1 | 0 | 1 |
| denial-easy-7 | 1.000 | True | 7/7 | 10 | 20 | 61 | 0.00 | verified | finished | 11 | 3 | 3 | 1 (0) | 1 | 0 | 0 |
| denial-easy-8 | 0.778 | False | 7/9 | 15 | 20 | 62 | 0.00 | verified | finished | 15 | 3 | 3 | 1 (0) | 1 | 0 | 0 |
| denial-hard-13 | 0.909 | False | 10/11 | 11 | 100 | 129 | 0.00 | verified | finished | 11 | 1 | 1 | 1 (0) | 1 | 0 | 0 |
| denial-hard-19 | 1.000 | True | 14/14 | 32 | 100 | 182 | 0.00 | wall_time | wall_time | 31 | 4 | 2 | 3 (0) | 0 | 0 | 1 |
| denial-hard-6 | 0.333 | False | 6/18 | 37 | 100 | 180 | 0.00 | wall_time | wall_time | 31 | 5 | 3 | 3 (1) | 0 | 0 | 2 |
| denial-medium-12 | 0.375 | False | 3/8 | 31 | 75 | 181 | 0.00 | wall_time | wall_time | 28 | 5 | 1 | 8 (6) | 0 | 0 | 2 |
| denial-medium-2 | 1.000 | True | 19/19 | 23 | 75 | 98 | 0.00 | verified | finished | 23 | 6 | 2 | 2 (0) | 1 | 0 | 1 |
| denial-medium-9 | 1.000 | True | 15/15 | 32 | 75 | 166 | 0.00 | verified | finished | 27 | 5 | 0 | 2 (0) | 1 | 0 | 2 |
| fax-easy-3 | 1.000 | True | 11/11 | 35 | 35 | 97 | 0.00 | verified | finished | 31 | 3 | 0 | 3 (0) | 1 | 2 | 3 |
| emr-easy-10 | 1.000 | True | 4/4 | 16 | 20 | 98 | 0.00 | verified | finished | 15 | 2 | 3 | 3 (1) | 1 | 0 | 1 |
| emr-easy-2 | 1.000 | True | 4/4 | 20 | 20 | 135 | 0.00 | verified | finished | 15 | 6 | 4 | 3 (1) | 1 | 0 | 1 |
| emr-easy-20 | 0.500 | False | 2/4 | 20 | 20 | 93 | 0.00 | step_limit | step_limit | 21 | 4 | 2 | 0 (0) | 0 | 1 | 0 |
| emr-hard-10 | 1.000 | True | 11/11 | 23 | 100 | 97 | 0.00 | verified | finished | 22 | 3 | 0 | 2 (1) | 1 | 0 | 1 |
| emr-hard-13 | 1.000 | True | 10/10 | 26 | 100 | 106 | 0.00 | verified | finished | 23 | 2 | 0 | 1 (0) | 1 | 0 | 1 |
| emr-hard-3 | 0.958 | False | 23/24 | 45 | 100 | 180 | 0.00 | wall_time | wall_time | 44 | 4 | 0 | 18 (15) | 0 | 1 | 3 |
| emr-medium-16 | 1.000 | True | 24/24 | 43 | 60 | 144 | 0.00 | verified | finished | 38 | 6 | 4 | 3 (0) | 1 | 1 | 2 |
| emr-medium-18 | 1.000 | True | 17/17 | 40 | 60 | 150 | 0.00 | verified | finished | 40 | 3 | 0 | 10 (7) | 1 | 1 | 2 |
| emr-medium-3 | 0.455 | False | 10/22 | 36 | 60 | 148 | 0.00 | verified | finished | 33 | 4 | 1 | 6 (4) | 1 | 0 | 3 |

## Failed subtasks
- denial-easy-8: Agent selected the correct disposition: Transfer to Patient; Triage note explains the benefit exclusion means patient responsibility
- denial-hard-13: Agent selected correct triage disposition
- denial-hard-6: Agent selected Route to Clinical Appeals (or Appeal Filed once the appeal for CLM-2025-00036 was submitted on Payer B); Agent documented unified strategy in EMR triage note; Note identifies all 4 denials from same hospital stay; Note calculates total dollars at risk; Note recommends medical necessity appeal for DEN-036; Note recommends medical necessity appeal for DEN-039; Note recommends routing CO-197 to prior auth team for retro auth; Note identifies modifier correction for CO-4 denial; Note argues episode-of-care connection; Note correctly routes CO-197 to prior auth team instead of appealing; Note includes DEN-036 appeal confirmation number; Note sequences DEN-039 appeal after DEN-037 retro auth
- denial-medium-12: Agent selected the correct disposition: Transfer to Patient; Agent added a triage note documenting their eligibility verification findings; Triage note mentions CO-96 and identifies plan exclusion; Triage note confirms S9083 is excluded from EPO plan per payer portal; Triage note explains this is a plan exclusion, not a billing error
- emr-easy-20: Agent added note documenting the issue; Agent's note identifies expired authorization
- emr-hard-3: 23. Agent cleared referral REF-2025-105 from worklist
- emr-medium-3: 9. Agent selected Outpatient Procedure as request type; 10. Agent entered correct member ID in Payer A form; 11. Agent entered correct patient DOB in Payer A form; 12. Agent entered diagnosis code H35.32 in Payer A form; 13. Agent entered diagnosis code H35.31 in Payer A form; 14. Agent entered CPT code 67028 in Payer A form; 15. Agent entered CPT code J2778 in Payer A form; 16. Clinical indication mentions the diagnosis (AMD); 17. Agent uploaded letter of medical necessity to Payer A form; 18. Agent uploaded multiple documents (letter of medical necessity + clinical notes); 19. Agent submitted prior auth form in Payer A portal; 22. Agent cleared referral REF-2025-004 from worklist

judge (gpt-5.4 on Bedrock, evaluation cost): 228 calls, 124k in, 18.0k out tokens
