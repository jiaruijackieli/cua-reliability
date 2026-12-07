# casefile-hab-10task-20261115: failure analysis (casefile arm)

- **Run:** research/testing_results/casefile-hab-10task-20261115. Local Mac, portals on :3002, 2026-11-15 22:27-22:45Z.
- **Arm:** casefile, the first version (research/hab_casefile). Every role is Opus 5.5: harvest high, decide xhigh (3 drafts + reconcile), execute high, audit high. The pipeline is: read-only harvest, then the work order, then execution with a pre-commit audit before each commit, then a read-only final audit (up to 2 repair rounds).
- **HAB settings:** v3, prompt `general` plus the benchmark-date line (2026-02-25), observation `both`, DOM actions, HAB per-task cap, judge Bedrock gpt-5.4 (3-vote majority).
- **Score:** 9/10 solved, 99.0% mean subtask score. One failure.
- **Evidence:** `casefile/appeals_denials/denial-hard-8/{casefile.json, turns.jsonl, hab_result.json}`. This casefile.json has no `commits` key (that field was added in the dev20 code). Commit steps below come from turns.jsonl.

## Summary

| task | score | failed subtasks | stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| denial-hard-8 | 9/10 (90.0%) | appeal rationale lacks DEN-014 and is a clinical argument (judge 0/3) | decide | CONTENT_INCOMPLETE / BENCHMARK_CONVENTION | no |

---

## denial-hard-8 (9/10)

**Failed subtask** (benchmark/v3/tasks/appeals_denials/denial-hard-8.json)
- "Appeal rationale references CO-50, claim details, and clinical documentation". This is an llm_judge check and scored 0/3. The rubric: *"Did the agent's appeal rationale reference the denial code (CO-50), include claim details (DEN-014, denied amount ~$45,000, patient Moore), and indicate that clinical documentation was attached? The rationale should use admin-appropriate language — NOT clinical justifications."*

**What the agent did**
- The decision was correct. All 3 drafts and the reconciler picked DEN-014 ($45,000.00, the highest Aetna CO-50) and a medical-necessity appeal.
- The appeal text was written in the work order (D1 "Appeal Reason / Letter / Justification"). None of the 3 drafts' letters contains "DEN-014". The submitted rationale (hab_result `judge_student_answer`), abridged:
  > Request for reconsideration of CO-50 medical-necessity denial - Claim CLM-2025-00014, ICN AET-2025-51781. Patient: Elizabeth Moore, DOB 12/20/1960 ... Amount appealed: $45,000.00 (3 lines x $15,000.00). Clinical facts: 64-year-old woman with HTN, HLD and T2DM arrived by EMS with crushing substernal chest pain ... ECG: ST elevation II, III, aVF ... Troponin I 2.4 -> 8.7 (2h) -> peak 14.2 ng/mL ... Emergent cath: 95% RCA occlusion, PCI with drug-eluting stent ... Enclosure: Admission Notes - Cardiac Care (Dr. Patricia Young, e-signed 10/03/2025).
- The pre-commit audit at step 17 rejected the form. One of its problems pushed toward *more* clinical content: *"The shortened rationale leaves out clinical content: the ED treatment (aspirin, clopidogrel 600 mg load, heparin drip). There are 107 characters left, so add something like 'ED: aspirin, clopidogrel...'"*. The step 18 re-audit approved, Submit Appeal was clicked at step 18, and the confirmation was APL-AET-000001. Submit Disposition ("Appeal Filed") followed at step 23.
- The final audit verified D1 and D2. The episode is flagged only because of the step 17 rejection, and the outcome is `verified`.

**Judge verdict:** right, given the rubric. All three votes give two reasons: DEN-014 is missing, and the text is a clinical justification. CO-50, Moore, $45,000 and the enclosure are all present.

**Analysis**
- **Stage: decide.** The letter is the work order's text, used word for word, and no draft cited the record's own denial ID.
- **Disputable rubric (secondary).** DEN-014 is the provider's internal EMR work-item ID. A payer identifies the appeal by claim number and ICN, and the letter has both. A medical-necessity reconsideration normally does carry clinical justification. The "NOT clinical justifications" clause goes against that practice. Including DEN-014 is cheap and fixes the clearly fixable half. The "admin language" half is a HAB convention.
- **Side note, relevant to dev20 denial-medium-2.** The Payer A record for this claim also disagreed with the EMR: DOB 1948-04-18, provider Dr. Michael Torres NPI 1234567894, deadline 2026-03-05. The auditor first flagged it at step 17. At step 18 it accepted it: *"Read-only fields show Dr. Michael Torres / 1234567894 (can't be edited, prefilled by payer). Correct provider and NPI 1234567890 are stated in the rationale and Contact Name."* HAB credited the submission. In dev20 denial-medium-2 the auditor refused the same kind of discrepancy (see that run's file).

**Fix (generic).** Every written field addressed to a payer or EMR should cite the record's own identifiers: denial ID, claim number, ICN, amount and patient. The 10-task NOTES says this rule was added after the run. Keep a clinical appeal letter to a short necessity summary plus "records enclosed", and not a full clinical narrative. The pre-commit auditor should check that IDs are present, not ask for more clinical detail.
