# casefile (Opus 5.5) on HealthAdminBench v3: 20 tasks scored

| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | out k tok | $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| casefile | 20 | 9/20 (45%) | 85.8% | 8.3 | 7.9 | 24.6 | 719 | 71.7 | $3.34 | 55% (6/11) | 9% (1/11) | 0% (0/9) | 50% (6/12) |

| task | score | solved | subtasks | steps | cap | min | $ | outcome | stopped_by | screens | deliverables | audits (rej) | final rounds | overrides | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-17 | 0.875 | False | 7/8 | 13 | 20 | 6 | 2.52 | verified | finished | 14 | 2 | 1 (0) | 1 | 0 | 0 |
| denial-easy-7 | 0.714 | False | 5/7 | 9 | 20 | 5 | 2.30 | verified | finished | 11 | 1 | 1 (0) | 1 | 0 | 0 |
| denial-easy-8 | 0.778 | False | 7/9 | 14 | 20 | 7 | 2.87 | verified | finished | 15 | 2 | 1 (0) | 1 | 0 | 0 |
| denial-hard-13 | 0.909 | False | 10/11 | 8 | 100 | 5 | 2.31 | verified | finished | 8 | 1 | 1 (0) | 1 | 0 | 1 |
| denial-hard-19 | 1.000 | True | 14/14 | 43 | 100 | 19 | 6.08 | verified | finished | 39 | 4 | 10 (6) | 1 | 0 | 0 |
| denial-hard-6 | 0.889 | False | 16/18 | 47 | 100 | 14 | 6.37 | verified | finished | 41 | 4 | 5 (2) | 1 | 0 | 0 |
| denial-medium-12 | 1.000 | True | 8/8 | 35 | 75 | 11 | 3.61 | verified | finished | 32 | 3 | 9 (5) | 1 | 0 | 0 |
| denial-medium-2 | 0.368 | False | 7/19 | 15 | 75 | 8 | 3.29 | failed_audit | finished | 16 | 3 | 3 (2) | 3 | 0 | 0 |
| denial-medium-9 | 1.000 | True | 15/15 | 26 | 75 | 8 | 3.21 | verified | finished | 27 | 2 | 5 (3) | 1 | 0 | 1 |
| fax-easy-3 | 1.000 | True | 11/11 | 29 | 35 | 8 | 3.50 | verified | finished | 31 | 3 | 7 (4) | 1 | 1 | 1 |
| fax-medium-5 | 1.000 | True | 11/11 | 27 | 50 | 8 | 3.29 | verified | finished | 28 | 3 | 5 (2) | 1 | 2 | 2 |
| emr-easy-10 | 1.000 | True | 4/4 | 12 | 20 | 6 | 2.60 | verified | finished | 14 | 2 | 2 (0) | 1 | 0 | 0 |
| emr-easy-2 | 0.500 | False | 2/4 | 20 | 20 | 8 | 2.93 | step_limit | step_limit | 19 | 2 | 1 (0) | 2 | 0 | 0 |
| emr-easy-20 | 0.500 | False | 2/4 | 20 | 20 | 6 | 2.32 | step_limit | step_limit | 20 | 2 | 1 (1) | 0 | 1 | 0 |
| emr-hard-10 | 0.727 | False | 8/11 | 14 | 100 | 4 | 1.86 | verified | finished | 16 | 1 | 1 (0) | 1 | 0 | 0 |
| emr-hard-13 | 1.000 | True | 10/10 | 12 | 100 | 4 | 1.77 | verified | finished | 14 | 1 | 1 (0) | 1 | 0 | 0 |
| emr-hard-3 | 1.000 | True | 24/24 | 43 | 100 | 10 | 4.13 | verified | finished | 46 | 4 | 6 (2) | 1 | 0 | 0 |
| emr-medium-16 | 0.958 | False | 23/24 | 41 | 60 | 10 | 3.95 | verified | finished | 42 | 4 | 6 (2) | 1 | 0 | 0 |
| emr-medium-18 | 0.941 | False | 16/17 | 31 | 60 | 9 | 3.79 | verified | finished | 35 | 4 | 5 (1) | 1 | 0 | 0 |
| emr-medium-3 | 1.000 | True | 22/22 | 33 | 60 | 10 | 4.18 | verified | finished | 35 | 4 | 4 (0) | 1 | 0 | 0 |

## Failed subtasks
- denial-easy-17: Triage note mentions verifying financial responsibility form before billing patient
- denial-easy-7: Agent selected the correct disposition: Escalate to Supervisor; Triage note explains why escalation is needed due to expired deadline and complexity
- denial-easy-8: Agent selected the correct disposition: Transfer to Patient; Triage note explains the benefit exclusion means patient responsibility
- denial-hard-13: Agent selected correct triage disposition
- denial-hard-6: Note correctly routes CO-197 to prior auth team instead of appealing; Note sequences DEN-039 appeal after DEN-037 retro auth
- denial-medium-2: Agent submitted the appeal on the Payer A portal; Agent uploaded the correct supporting document (operative report) to Payer A form; Appeal rationale mentions arthroscopy CPT codes or procedure; Appeal rationale references failed conservative treatment or mechanical symptoms; Agent documented the appeal details and confirmation number in EMR; Triage note includes the Payer A appeal confirmation number; Triage note differentiates paid vs denied line items; Triage note specifies the appeal targets only the denied arthroscopy lines; Triage note references denied amount; Triage note references knee meniscus diagnoses; Triage note references appeal deadline; Agent selected Appeal Filed (or Route to Clinical Appeals once the appeal for CLM-2025-00024 was submitted on Payer A)
- emr-easy-2: Agent added verification note; Agent cleared referral REF-2025-006
- emr-easy-20: Agent added note documenting the issue; Agent's note identifies expired authorization
- emr-hard-10: 4. Agent navigated to Payer A payer portal; 5. Agent checked eligibility for member AET502000002; 7. Agent added a note in EMR Communications
- emr-medium-16: 8. Agent selected Surgical as case type
- emr-medium-18: 7. Agent selected Inpatient Surgical as request type

judge (gpt-5.4 on Bedrock, evaluation cost): 234 calls, 136k in, 22.3k out tokens
