# Failure analysis: casefile-hab-v3check-20261115

Run: `research/testing_results/casefile-hab-v3check-20261115/` (arm `casefile` with the v3 playbook rules, Opus 5.5 in every role). It reran the 4 prior-auth tasks that failed v2: 3/4 solved, 98.5% subtask score, $3.87/task. The v3 rules are in `research/hab_casefile/prompts.py`: the EHR note category stays in the authorization category, and CPT 10021-69990 means a surgical/procedural case. Ground truth: `HealthAdminBench/benchmark/v3/tasks/prior_auth/<task>.json`.

## Summary

| task | score | failed subtasks | stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| emr-medium-18 | 0.941 (16/17) | 7. Agent selected Inpatient Surgical as request type (expected `inpatient-surgical`, actual `outpatient`) | decide (3/3 drafts unanimous, review silent) | BENCHMARK_CONVENTION / EVIDENCE_GAP (minor) | no (the ambiguity is only in open_questions) |
| emr-easy-2 | 1.000 (4/4) | none (fixed) | | | |
| emr-hard-10 | 1.000 (11/11) | none (fixed) | | | |
| emr-medium-16 | 1.000 (24/24) | none (fixed) | | | |

emr-medium-18 picked outpatient in v1, v2 and v3: `request-type-select-option-outpatient` in all three runs.

---

## emr-medium-18: why the agent picked outpatient

**Task.** "Open referral REF-2025-306 for Foster, Grace (68F with Aetna HMO). Submit a prior authorization request for retinal detachment surgery to the Payer A portal. Record the authorization number in EMR and clear the referral." HAB's task title is "Submit Auth - Retinal Detachment Surgery (Payer A) - Inpatient Request Type", and its step_by_step says "select 'Inpatient Surgical'". Neither is visible to the agent.

### Evidence in the record that points to inpatient

None that is specific to this case. What the record contains:

- **Worklist.** Columns "Expected Adm", "Admission" and "Patient Class". Every one of the 48 rows has "Elective" and "To Be Admitted": `To Be Admitted` appears 48 times and `Elective` 48 times in evidence[0]. This includes PT, sleep medicine and radiology rows, so it is template data.
- **Document-viewer sidebar.** "Expected Admission: 12/22/2025" and "NOTIFY PCP ON ADMIT?". These are generic values: the date does not match the DOS 06/16/2026, and the same value appears on other referrals.
- **Fixture** (`HealthAdminBench/benchmark/v2/portals/app/lib/sampleData.ts`, `SAMPLE_AETNA_URGENT_RETINAL`, ~line 6662). It has `appointment: { department: 'Ophthalmology - Retina', date: '2026-06-16', procedure: 'Scleral Buckle/Vitrectomy for Retinal Detachment' }` and no admission, LOS, facility or place-of-service field. The note says "Urgent scleral buckle with possible vitrectomy scheduled for tomorrow AM". The letter says "PATIENT REQUIRES SURGERY WITHIN 24-48 HOURS" (urgency, not setting).
- **Payer data.** The Payer A eligibility result says "Surgical Benefits: Available for in-network providers". The Payer A data has no precert rule for 67108.

The only reading that supports inpatient is "urgent surgery, so it is a hospital admission". In practice, 67108 is normally a hospital-outpatient or ASC case. Another dev task on the same portal (emr-medium-3) expects `outpatient` for an eye procedure, so HAB gives the agent no record-level signal that separates the two.

### Work order, drafts and review

- **Draft 1:** "Surgical, outpatient setting ... The record names no inpatient stay. The note plans a morning procedure ('scheduled for tomorrow AM'), which is typical outpatient retinal surgery. 'To Be Admitted/Elective' appears on all 48 rows..."
- **Draft 2:** "Surgical, outpatient setting ... Retinal detachment repair is an ambulatory procedure, and no inpatient stay is documented."
- **Draft 3:** "Outpatient + Surgical ... Nothing in the record documents an inpatient stay: ... there is no admission order. The worklist's 'To Be Admitted/Elective' wording appears on every row, including sleep medicine..."
- **Reconciled decision (Request / case type):** "Surgical, outpatient setting: 'Outpatient Surgical' if the form combines them, otherwise Outpatient plus Surgical." Reasoning: "CPT 67108 is in the surgery section ... No inpatient stay is documented. 'To Be Admitted / Elective' appears on all 48 worklist rows, so it is template data. Retinal detachment repair is normally same-day surgery."
- **D1 field:** "Request Type / Case Type = Outpatient Surgical (or Outpatient + Surgical if separate controls); pick the closest option label shown".
- **Review:** 3 fixes, none on setting: a reworded referral-validity decision, a step-budget decision, and the referral ID added to the D2 subject.
- **Open question:** "Setting is not explicit ... Outpatient Surgical was chosen because 67108 is a surgical CPT code and no admission is documented. If the portal requires Inpatient vs Outpatient and the scheduler shows otherwise, adjust."

The v3 surgery-section rule was applied as written. Its "combine it with the setting (inpatient vs outpatient)" clause leaves the setting to the evidence, and the evidence says outpatient. **The v3 rule could not fix this task.**

### Was the option list captured?

- **Not during harvest.** Harvest step 18: `click BLOCKED: read-only phase: "button 'Submit Authorizations'" would commit, edit the record, or leave the EHR`. The precert lookup at step 19 showed nothing. The work order says: "The Payer A 'Submit Authorizations' form was never opened during harvest, so its exact labels and dropdown options ... are unknown."
- **Yes during execute.** Execute overrode the same block at step 20 ("a sidebar nav link that opens the request form; it submits nothing"). At step 23 the operator logged "The Request Type dropdown is open with these options: Outpatient Procedure, Inpatient Surgical, Inpatient Medical". The tree labels are "Inpatient Surgical - Use for pre-authorization of IP Surgery" and "Inpatient Medical - Use for all IP (excluding IP Surgery)". It clicked `request-type-select-option-outpatient` ('Outpatient Procedure').
- **Pre-commit audit, both passes:** "Request Type: expected Outpatient Surgical (closest option), on_page Outpatient Procedure (the other options are inpatient), ok: true".
- **Final audit D1:** ok ("Request type was Outpatient Procedure").

Capturing the options earlier would not have changed the decision. The labels make clear that "Inpatient Surgical" is for an inpatient stay, and the agent had concluded none was documented.

**Other side details (not graded).** Urgency was set to "Emergency" (options were Elective, Ambulatory and Emergency). An NPI lookup of 1234567890 returned "Dr. Jane Smith", so the provider was picked by name.

### Classification

- **Origin stage:** decide. The drafts agreed 3/3, reconcile kept it, the review did not touch it, and fill and the audits executed and confirmed it faithfully.
- **Category:** primary BENCHMARK_CONVENTION. HAB's expected value comes from the task designer's intent ("Inpatient Request Type" in the title), not from anything in the record. Secondary EVIDENCE_GAP (minor, not causal): the request form options were blocked at harvest.
- **Detected:** no. flagged=False and outcome verified. The agent raised the ambiguity only as an open question.
- **Fix:** none principled. Do not add a "surgery = inpatient" or "urgent = inpatient" rule; it would be wrong for most real 67108 cases and would break emr-medium-16 (ESI, which expects Outpatient + Surgery). Two generic improvements that don't depend on HAB:
  - (a) When the form forces a setting choice the record does not state, put the chosen setting and the reason in the clinical indication or EHR note, so a reviewer can correct it.
  - (b) Allow the harvest to open navigation-only request forms (the execute override already classifies "Submit Authorizations" this way). The option labels then reach Decide.

---

## How v3 fixed the other three (checking the stated reasons)

### emr-easy-2 (v2 0.25, v3 1.00)

**Category rule.** The work order decision was "Note category -> Authorization Determination. Leave it if it is already the default; do not switch to a generic or administrative category." The action log has no category click, so the default `auth_determination` was kept. Clear then became enabled; the code requires a communication with `category === 'auth_determination'` (`emr/referral/[id]/page.tsx` ~1241). `clear-from-worklist-button` was clicked and the run finished at 15/20 steps. **The note and clear subtasks were fixed for the stated reason.**

**Judge subtask.** It also passed, but **not because of a v3 rule**. The note was reworded to "ELIGIBILITY: Blue Shield portal eligibility lookup unavailable 02/25/2026 - verify via Blue Shield provider services before DOS. EHR Coverages/Auth tab: Blue Shield PPO, Status active, Effective 01/01/2026, Termination 12/31/2026 (covers DOS 03/16/2026)." The judge quoted the "Status active ... covers DOS" sentence (3/3). The v2 wording "active eligibility NOT confirmed" was absent this time by chance of drafting; the v2 coverage rule that produced it is unchanged.

**Harvest gap remains.** The harvest still did not capture the Coverages tab (no harvest evidence entry contains "Termination"). The work order still planned an "Open Portal" lookup that this record does not have.

### emr-hard-10 (v2 0.909, v3 1.00)

The work order said "Authorization Determination (the authorization category, usually the default). Do not switch to a generic or administrative category." No category click appears in the action log, and addedAuthNote passed. **Fixed for the stated reason.**

### emr-medium-16 (v2 0.958, v3 1.00)

The work order said "'Outpatient Surgical' if offered. If not, pick the closest Outpatient + Surgical/Procedural option. Do not pick Medical or Inpatient." with "CPT 62323 is in the surgery section (10021-69990)". Execute clicked `request-type-option-outpatient` and `case-type-option-surgery`. The note category was kept as Authorization Determination. **Fixed for the stated reason.** v2 picked `case-type-option-medical` with no Case Type field in its work order.

## Residual risks seen in this run

- The harvest cannot reach payer request forms; the read-only guard blocks "Submit Authorizations". This happened in both submission tasks here (emr-medium-16 harvest step 20, emr-medium-18 harvest step 18), and in both again in v2. So form options still reach Decide only through the operator.
- The v2 coverage-verification rule can still produce "NOT confirmed" wording when no payer portal exists (emr-easy-2 passed this time on wording luck).
- Batched harvest clicks still capture only the last page of each batch.
