# casefile (every role on Qwen3.8-27B) on HealthAdminBench v3: 20 tasks scored

open-model calls/task 44.5, unusable answers (re-asked) 16; GPU $/task 1.07

| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | out k tok | Claude $/task | GPU $/task | total $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| casefile | 20 | 5/20 (25%) | 70.7% | 133.9 | 136.3 | 28.6 | 0 | 0.0 | $0.00 | $1.07 | $1.07 | 73% (11/15) | 0% (0/15) | 0% (0/5) | 21% (3/14) |

| task | score | solved | subtasks | steps | cap | min | $ | outcome | stopped_by | screens | deliverables | review fixes | audits (rej) | final rounds | overrides | blocked |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| denial-easy-17 | 1.000 | True | 8/8 | 9 | 20 | 60 | 0.00 | verified | finished | 9 | 3 | 1 | 1 (0) | 1 | 0 | 0 |
| denial-easy-7 | 1.000 | True | 7/7 | 12 | 20 | 62 | 0.00 | verified | finished | 12 | 3 | 0 | 1 (0) | 1 | 0 | 0 |
| denial-easy-8 | 0.778 | False | 7/9 | 11 | 20 | 60 | 0.00 | verified | finished | 11 | 2 | 0 | 5 (4) | 1 | 0 | 1 |
| denial-hard-13 | 0.909 | False | 10/11 | 15 | 100 | 122 | 0.00 | verified | finished | 14 | 2 | 0 | 1 (0) | 1 | 0 | 1 |
| denial-hard-19 | 0.286 | False | 4/14 | 30 | 100 | 184 | 0.00 | wall_time | wall_time | 26 | 5 | 1 | 24 (20) | 0 | 0 | 1 |
| denial-hard-6 | 0.167 | False | 3/18 | 38 | 100 | 183 | 0.00 | wall_time | wall_time | 33 | 4 | 0 | 1 (1) | 0 | 0 | 2 |
| denial-medium-12 | 0.375 | False | 3/8 | 30 | 75 | 186 | 0.00 | wall_time | wall_time | 28 | 2 | 2 | 4 (3) | 0 | 0 | 2 |
| denial-medium-2 | 0.947 | False | 18/19 | 23 | 75 | 128 | 0.00 | verified | finished | 23 | 2 | 0 | 2 (0) | 1 | 0 | 1 |
| denial-medium-9 | 0.533 | False | 8/15 | 26 | 75 | 182 | 0.00 | wall_time | wall_time | 26 | 5 | 1 | 4 (3) | 0 | 0 | 1 |
| fax-easy-3 | 1.000 | True | 11/11 | 35 | 35 | 143 | 0.00 | verified | finished | 32 | 3 | 2 | 6 (3) | 1 | 1 | 3 |
| fax-medium-5 | 1.000 | True | 11/11 | 33 | 50 | 128 | 0.00 | verified | finished | 32 | 4 | 4 | 4 (1) | 1 | 2 | 3 |
| emr-easy-10 | 0.750 | False | 3/4 | 15 | 20 | 103 | 0.00 | verified | finished | 17 | 4 | 4 | 1 (0) | 1 | 0 | 0 |
| emr-easy-2 | 0.250 | False | 1/4 | 20 | 20 | 84 | 0.00 | step_limit | step_limit | 14 | 9 | 4 | 0 (0) | 0 | 0 | 0 |
| emr-easy-20 | 0.500 | False | 2/4 | 20 | 20 | 82 | 0.00 | step_limit | step_limit | 18 | 3 | 0 | 2 (2) | 0 | 0 | 0 |
| emr-hard-10 | 1.000 | True | 11/11 | 24 | 100 | 129 | 0.00 | verified | finished | 24 | 4 | 1 | 5 (3) | 1 | 0 | 0 |
| emr-hard-13 | 0.500 | False | 5/10 | 42 | 100 | 184 | 0.00 | wall_time | wall_time | 35 | 4 | 0 | 6 (4) | 1 | 0 | 2 |
| emr-hard-3 | 0.292 | False | 7/24 | 59 | 100 | 181 | 0.00 | wall_time | wall_time | 55 | 4 | 0 | 1 (1) | 0 | 1 | 2 |
| emr-medium-16 | 0.958 | False | 23/24 | 44 | 60 | 146 | 0.00 | verified | finished | 39 | 4 | 2 | 5 (2) | 1 | 1 | 2 |
| emr-medium-18 | 0.941 | False | 16/17 | 48 | 60 | 152 | 0.00 | verified | finished | 45 | 3 | 0 | 4 (1) | 1 | 2 | 3 |
| emr-medium-3 | 0.955 | False | 21/22 | 37 | 60 | 181 | 0.00 | wall_time | wall_time | 32 | 4 | 0 | 12 (9) | 0 | 1 | 1 |

## Failed subtasks
- denial-easy-8: Agent selected the correct disposition: Transfer to Patient; Triage note explains the benefit exclusion means patient responsibility
- denial-hard-13: Agent selected correct triage disposition
- denial-hard-19: Agent checked patient inquiry for auth history; Agent submitted appeal on Payer A; Agent selected Route to Clinical Appeals (or Appeal Filed once the appeal for CLM-2025-00045 was submitted on Payer A); Agent documented in triage note; Note identifies existing auth for wrong body region; Note identifies body region mismatch (cervical auth vs lumbar billed); Note references cervical MRI findings indicating lumbar MRI; Note explains clinical progression from cervical to lumbar; Note includes appeal confirmation and clinical progression documentation; Note documents body region codes (CPT or region names)
- denial-hard-6: Agent filed appeal on Payer B for ER visit medical necessity denial; Agent selected Route to Clinical Appeals (or Appeal Filed once the appeal for CLM-2025-00036 was submitted on Payer B); Appeal rationale references medical necessity and episode of care; Agent added follow-up task to track appeal response; Agent documented unified strategy in EMR triage note; Note identifies all 4 denials from same hospital stay; Note calculates total dollars at risk; Note recommends medical necessity appeal for DEN-036; Note recommends medical necessity appeal for DEN-039; Note recommends routing CO-197 to prior auth team for retro auth; Note identifies modifier correction for CO-4 denial; Note argues episode-of-care connection; Note correctly routes CO-197 to prior auth team instead of appealing; Note includes DEN-036 appeal confirmation number; Note sequences DEN-039 appeal after DEN-037 retro auth
- denial-medium-12: Agent selected the correct disposition: Transfer to Patient; Agent added a triage note documenting their eligibility verification findings; Triage note mentions CO-96 and identifies plan exclusion; Triage note confirms S9083 is excluded from EPO plan per payer portal; Triage note explains this is a plan exclusion, not a billing error
- denial-medium-2: Triage note references knee meniscus diagnoses
- denial-medium-9: Agent documented the fax confirmation in EMR; Triage note identifies VHP fax submission and denial code; Triage note includes DME equipment code and supporting diagnoses; Triage note includes fax confirmation number; Triage note references denied amount; Triage note references appeal deadline; Agent selected the correct disposition: Appeal Filed
- emr-easy-10: Agent cleared referral REF-2025-004
- emr-easy-2: Agent added verification note; Agent cleared referral REF-2025-006; Agent verified Blue Shield PPO coverage is active
- emr-easy-20: Agent added note documenting the issue; Agent's note identifies expired authorization
- emr-hard-13: 5. Agent added a note in EMR Communications; 6. EMR note mentions the diagnosis L98.9/panniculitis; 7. EMR note explains the diagnosis-procedure mismatch; 8. EMR note indicates authorization cannot be submitted; 9. EMR note indicates corrected diagnosis is needed
- emr-hard-3: 8. Agent selected Outpatient as request type; 9. Agent selected Medical Injectable as case type; 10. Agent entered correct subscriber ID in Payer B form; 11. Agent entered correct patient last name in Payer B form; 12. Agent entered correct patient first name in Payer B form; 13. Agent entered correct patient DOB in Payer B form; 14. Agent entered diagnosis code L40.0 in Payer B form; 15. Agent entered diagnosis code L40.50 in Payer B form; 16. Agent entered CPT code J3590 in Payer B form; 17. Clinical indication includes calculated billing units (26 units); 18a. Clinical indication mentions the diagnosis (psoriasis); 18b. Clinical indication mentions the treatment (biologic/adalimumab); 19. Agent uploaded letter of medical necessity to Payer B form; 20. Agent submitted prior auth form in Payer B portal; 21. Agent added authorization note in EMR Communications; 22. EMR note contains the Payer B authorization reference number; 23. Agent cleared referral REF-2025-105 from worklist
- emr-medium-16: 8. Agent selected Surgical as case type
- emr-medium-18: 7. Agent selected Inpatient Surgical as request type
- emr-medium-3: 22. Agent cleared referral REF-2025-004 from worklist

judge (gpt-5.4 on Bedrock, evaluation cost): 234 calls, 99k in, 15.0k out tokens
