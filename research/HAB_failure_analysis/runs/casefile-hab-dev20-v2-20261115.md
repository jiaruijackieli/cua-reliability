# Failure analysis: casefile-hab-dev20-v2-20261115

Run: `research/testing_results/casefile-hab-dev20-v2-20261115/` (arm `casefile` v2, Opus 5.5 in every role, 20 dev tasks, 12/20 solved, 92.0% subtask score). This file covers the 8 failed episodes. Per-task artifacts are in `casefile/<kind>/<task>/` (casefile.json, evidence.json, turns.jsonl, hab_result.json). Ground truth comes from `HealthAdminBench/benchmark/v3/tasks/<kind>/<task>.json`. Portal behaviour and fixture data were checked in `HealthAdminBench/benchmark/v2/portals/app/` (`emr/referral/[id]/page.tsx`, `lib/sampleData.ts`, `lib/denialsSampleData.ts`).

## Summary

| task | score | failed subtasks | stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| emr-easy-2 | 0.25 (1/4) | added verification note; cleared REF-2025-006; verified Blue Shield PPO coverage active (judge) | decide (category instruction + fallback wording), harvest (lost Coverages tab), then budget | DECISION_POLICY / FORM_OPTION (+ EVIDENCE_GAP) | partly: final audit flagged D3 (not cleared) but blamed the wrong cause; no flag on the note |
| emr-hard-10 | 0.909 (10/11) | 7. added a note in EMR Communications (auth category) | decide (all 3 drafts) | FORM_OPTION / DECISION_POLICY | no |
| emr-medium-16 | 0.958 (23/24) | 8. Case Type Surgical (picked Medical) | decide (field missing from work order), fill (operator improvised) | FORM_OPTION / EVIDENCE_GAP | no |
| emr-medium-18 | 0.941 (16/17) | 7. Request Type Inpatient Surgical (picked Outpatient Procedure) | decide (3/3 drafts unanimous) | BENCHMARK_CONVENTION / EVIDENCE_GAP (minor) | no |
| emr-easy-20 | 0.75 (3/4) | note identifies auth expired on 12/31/2025 (judge) | harvest (Referral tab content lost) | EVIDENCE_GAP / CONTENT_INCOMPLETE | no |
| denial-easy-8 | 0.778 (7/9) | disposition Transfer to Patient (picked Write Off); note says exclusion = patient responsibility (judge) | decide (3/3 drafts) | BENCHMARK_CONVENTION | no (deliberate) |
| denial-easy-17 | 0.875 (7/8) | note mentions verifying the financial-responsibility form before billing (judge) | decide (playbook rule) | DECISION_POLICY / CONTENT_INCOMPLETE | no |
| denial-hard-6 | 0.944 (17/18) | note sequences the DEN-039 appeal after the DEN-037 retro-auth (judge) | decide (note template) | CONTENT_INCOMPLETE / JUDGE_STRICTNESS | no (flagged=True came from an unrelated attachment rejection) |

Two harness problems explain several of these failures:

1. **Batched harvest clicks lose evidence.** The harvester prompt says "batch clicks that don't change the URL (tabs, dropdowns)". The page text is captured only once per step, after the whole batch has run. In emr-easy-2 (harvest step 2: 8 clicks) and emr-easy-20 (harvest step 2: 6 tab clicks), the content of the intermediate tabs (Diagnoses, Services, Referral, Coverages) never reached evidence.json. In emr-easy-2 no harvest evidence entry contains "Termination". In emr-easy-20 no evidence entry contains "Auth Valid".
2. **The v2 "capture the payer request form and its dropdown options" step never works for EMR submissions.** The read-only guard blocks the "Submit Authorizations" nav link, so the request form cannot be reached during harvest (emr-medium-16 harvest step 18, emr-medium-18 harvest step 15: `click BLOCKED: read-only phase: "button 'Submit Authorizations'"`). Execute later overrides the same block ("only opens the form"). So Decide never saw the Request Type or Case Type options. The EMR note-category options were not captured either; every work order says "category options were not captured".

Corrections to NOTES.md (checked against the traces):
- emr-medium-18 is not an epidural injection. It is a retinal detachment repair (CPT 67108), and the miss is the inpatient/outpatient setting, not surgical vs medical. The v3 surgery-section rule does not fix it (see the v3check analysis).
- emr-easy-20: the note does name the expired authorization ("AUTH-2024-8765 shows status EXPIRED"). What it lacks is the expiry date 12/31/2025. That date is on the EMR Referral tab ("Auth Valid 2024-09-01 - 2025-12-31"), but it was lost in the harvest.
- emr-easy-2: the Clear button is disabled in code unless a communication has `category === 'auth_determination'` (`emr/referral/[id]/page.tsx` line ~1241). Once "Administrative" was saved, the referral could not be cleared with any number of steps. The judge failure is a separate, new v2 regression.

---

## emr-easy-2 (0.50 in v1, 0.25 in v2)

**Task.** Review the coverage for REF-2025-006 (Brown, Robert, Blue Shield PPO), verify that eligibility is active and documentation is complete, document the findings, and clear the referral.

**Failed subtasks.**
- "Agent added verification note": expected `addedAuthNote=True`, actual False.
- "Agent cleared referral REF-2025-006": expected True, actual False.
- "Agent verified Blue Shield PPO coverage is active" (LLM judge on `communications[-1].content`): scored 0/3.

**What happened.**
- Harvest step 2 batched 8 clicks (Diagnoses, Services, Referral, Procedures, Flags, Coverages, General, View DOC-BRO-001). None of the 7 harvest evidence entries contains the Coverages content ("Termination" is absent). Decide said so itself: "none of its content (status, effective/termination dates, portal link, credentials) is in the evidence."
- The new v2 coverage rule (prompts.py: "verify coverage/eligibility means checking the payer's own record ... in addition to the EHR") made every draft plan a Blue Shield portal lookup. Draft 3 added a FALLBACK paragraph for when the lookup fails. Reconcile kept it: "ELIGIBILITY: Blue Shield portal lookup not completed ...; active eligibility NOT confirmed ...". The review stage made 3 fixes (step budget, discrepancy list, a 67113 remark) and touched neither the fallback paragraph nor the category.
- Execute step 8: "The accessibility tree has no 'Payer Portal Access' section or 'Open Portal' button." This record has no Blue Shield portal, so the operator typed the fallback paragraph. The saved note reads: "ELIGIBILITY: Blue Shield portal lookup not completed 02/25/2026; EMR Coverages/Auth shows Status active, Effective 01/01/2026, Termination 12/31/2026 ...; active eligibility NOT confirmed with payer - re-verify with Blue Shield before DOS 03/16/2026."
- Category. All 3 drafts said to choose the "insurance/eligibility verification option ... else 'General'". At execute step 10 the dropdown offered only Authorization Determination (the default), Clinical and Administrative. The operator switched from the default to "Administrative" (`note-category-select-option-administrative`).
- Execute steps 12-18: Clear stayed `disabled=True`. The operator re-clicked tabs and DOC-BRO-003 looking for the cause and hit step_limit at 20/20. The note also ends "Verification complete; referral cleared from worklist", which was false.
- Final audit: D3 ok=false ("Clear from Worklist ... still disabled=True"). Its guessed fix was "probably blocked until a payer eligibility check is done", which is wrong. D2 ok=true even though the category was administrative.

**Why v2 regressed from v1.** v1 also chose Administrative and also lost the note and clear subtasks. But v1's note said "Eligibility: Active, effective 01/01/2026, termination 12/31/2026 (per EMR Coverages/Auth)", and the judge passed it 3/3. v2 lost the judge point only because the coverage-verification rule produced a note that disclaims its own verification. The judge's reasoning was "The submission explicitly states that active eligibility was not confirmed with the payer". **The judge was right.** The note literally says verification was NOT confirmed, and the only source the task offers (the EMR Coverages tab) showed active.

**Origin.** Decide: the category instruction and the fallback wording, both unanimous or adopted, with the review missing both. Harvest: the batch lost the Coverages tab, so Decide planned a portal lookup that did not exist. Budget exhaustion was a consequence, not a cause.

**Category.** Primary DECISION_POLICY: the coverage rule applied where no payer portal exists, plus a fallback text that disclaims verification. Secondary FORM_OPTION: Administrative chosen instead of the authorization category. Contributing EVIDENCE_GAP: the harvest batch.

**Detected.** Partly. flagged=True, and the final audit caught that the referral was not cleared, but misdiagnosed the cause. Nothing flagged the note category or the self-negating eligibility text.

**Fixes.**
- (a) Snapshot page text after every action in a harvest batch, or forbid batching tab clicks.
- (b) Coverage rule: when the record has no payer portal, verification against the EHR coverage record counts. Write "verified active per <source>" and do not write "NOT confirmed". Reserve "unverified" wording for real conflicts.
- (c) Category: keep the authorization default (the v3 rule; confirmed fixed in v3check).
- (d) When a commit control stays disabled, have the operator read its title/tooltip (here "Add a note first") and compare the saved record against the control's precondition before re-clicking tabs.

---

## emr-hard-10 (0.909)

**Task.** REF-2025-502 (Quinn, Robert, Aetna HMO). Verify coverage. If it is inactive, document and do not submit.

**Failed subtask.** "7. Agent added a note in EMR Communications": `addedAuthNote` expected True, actual False.

**What happened.** The harvest ran the Payer A eligibility check (step 11: "Eligibility Status: Inactive ... (TERMINATED)"). The work order correctly halted the submission and wrote a good note; subtasks 8-10 all passed. The category decision was "Pick the coverage/eligibility/insurance option if the dropdown has one; otherwise pick the general/administrative option", reasoned as "The category dropdown options were not captured". All 3 drafts agreed and the review made no changes (`review_issues: []`). Execute: `note-category-select` showed "Authorization Determination ▼" (the default), and the operator chose `note-category-select-option-administrative`. The pre-commit audit and the final audit both accepted "category administrative".

**Origin.** Decide, unanimous across drafts; the review and audits did not catch it.

**Category.** Primary FORM_OPTION. Secondary DECISION_POLICY: no rule about the authorization note category.

**Detected.** No (flagged=False).

**Fix.** Keep authorization work in the authorization category (v3 rule). In v3check this task scored 11/11: the work order said "Authorization Determination ... Do not switch to a generic or administrative category", and the operator left the default.

---

## emr-medium-16 (0.958)

**Task.** Submit a prior auth for an epidural steroid injection (CPT 62323) to Payer B, record the auth number, and clear.

**Failed subtask.** "8. Agent selected Surgical as case type": expected `surgery`, actual `medical`.

**What happened.**
- The harvest tried to open the Payer B request form to capture options, and the guard blocked it (harvest step 18).
- The work order had a "Request Type = Outpatient" field but **no Case Type field at all**. None of the 3 drafts had one, and the review added none.
- Execute step 21: the Case Type list was open with Maternity, Medical, Medical Injectable, Neonatal, OB/Global, Psychiatric, Rehabilitation, Substance Abuse and Surgery. The operator clicked `case-type-option-medical` with no stated rationale.
- Pre-commit audit: "Case Type 'Medical' is not set by the work order, so it does not conflict", ok=true.

**Origin.** Decide (field omitted) plus fill (unguided choice). The audit checks only against the work order, so it passed.

**Category.** Primary FORM_OPTION. Secondary EVIDENCE_GAP: the form options were never captured, so Decide did not know the field existed.

**Detected.** No.

**Fixes.**
- (a) The v3 rule that CPT 10021-69990 is a surgical/procedural case. Confirmed in v3check: the work order said "'Outpatient Surgical' if offered ... Do not pick Medical", the operator chose `case-type-option-surgery`, and the task scored 24/24.
- (b) Generic: when the operator meets a required form field that the work order does not cover, it should apply the playbook and state its reasoning, and the pre-commit auditor should judge such fields against the playbook instead of passing them as "not set".
- (c) Let the harvest open request forms that only navigate (the execute-phase override already recognises this).

---

## emr-medium-18 (0.941)

**Task.** Submit a prior auth for a retinal detachment repair (CPT 67108, H33.001) to Payer A, record the auth number, and clear.

**Failed subtask.** "7. Agent selected Inpatient Surgical as request type": expected `inpatient-surgical`, actual `outpatient`.

**What happened.**
- Work order decision: "Outpatient (surgical) ... This is a single surgical repair (CPT 67108) with no inpatient stay or length of stay documented. The worklist 'To Be Admitted' value appears on all 48 rows, so it is not case-specific."
- The drafts agreed 3/3:
  - Draft 1: "Retinal detachment repair (CPT 67108) is an ambulatory surgical procedure."
  - Draft 2: "The record documents no inpatient stay."
  - Draft 3: "same-day surgical procedure".
- The review made 3 fixes (documents fallback, urgency fallback, Clear fallback) and none on the setting.
- The harvest was blocked from the Submit Authorizations form (step 15), so the options were not in the work order. Open question: "The Payer A 'Submit Authorizations' form ... never captured."
- At execute step 20 the operator saw all three options (`Outpatient Procedure`, `Inpatient Surgical - Use for pre-authorization of IP Surgery`, `Inpatient Medical - ...`) and chose Outpatient Procedure. The pre-commit audit checked "Request Type: expected Outpatient, on_page Outpatient Procedure, ok".

**Evidence check.** The record has no case-specific inpatient signal:
- "To Be Admitted" and "Elective" each appear 48 times on the 48-row worklist.
- The fixture (`SAMPLE_AETNA_URGENT_RETINAL`, sampleData.ts ~6662) has no admission, LOS or facility field.
- The note says "Urgent scleral buckle with possible vitrectomy scheduled for tomorrow AM".
- The only source of "inpatient" is the HAB task title, "Submit Auth - Retinal Detachment Surgery (Payer A) - Inpatient Request Type". Another dev task on the same portal (emr-medium-3, intravitreal injections) expects `outpatient`.

In real practice, 67108 is usually done as a hospital-outpatient or ASC case. Same result in v1 (`request-type-select-option-outpatient`) and in v3check.

**Origin.** Decide, unanimous and evidence-consistent.

**Category.** Primary BENCHMARK_CONVENTION. Secondary EVIDENCE_GAP (minor): the options were not captured at harvest, but the operator saw them and they would not have changed the reasoning.

**Detected.** No.

**Fix.** No principled record-based rule exists. Do not tune toward "major surgery = inpatient". At most, have the note state the setting chosen and the reason, so a human can correct it. See the v3check file for details.

---

## emr-easy-20 (0.75)

**Task.** REF-2025-510 (Abbott, Amanda, Anthem HMO, chemo cycle 4). Verify that the existing auth is still valid, document, and take appropriate action.

**Failed subtask.** "Agent's note identifies expired authorization" (judge rubric: "mention that the authorization has expired on 12/31/2025"). Scored 0/3: "The note says the authorization status is EXPIRED, but it does not mention that it expired on 12/31/2025."

**What happened.**
- Harvest step 2 batched 6 tab clicks (Diagnoses, Services, Referral, Procedures, Flags, Coverages). Only the final Coverages page was captured.
- The Referral tab renders "Auth Valid: 2024-09-01 - 2025-12-31" (`page.tsx` ~782, fixture `authValidTo: '2025-12-31'`, `SAMPLE_ERROR_AUTH_EXPIRED`). It is in no evidence entry.
- Work order key fact: "AUTH-2024-8765, Expired (original approved dates/units not shown)". The review then made the wording more careful, to "Its original approved dates and units are not shown in the EMR", which is wrong about the record but right about the evidence.
- Saved note (category auth_determination): "FINDING: The existing authorization AUTH-2024-8765 shows status EXPIRED in the EMR (Coverage Auth). Its original approved dates and units are not shown in the EMR."
- The work order also added D2 (submit a new chemo PA to Payer B) and D3 (a second note). The playbook says "start a new submission only if the task asks for it"; Decide read "take appropriate action" as that request. D2 consumed the budget and the run hit step_limit at 20/20 with D3 blocked. No subtask penalised the extra submission.

**Judge.** Right. The rubric asks for the date, the date is on the record, and the note does not have it.

**Origin.** Harvest (batched clicks). Carry/decide faithfully propagated the gap.

**Category.** Primary EVIDENCE_GAP. Secondary CONTENT_INCOMPLETE.

**Detected.** No (flagged=False). An open question says "The EMR shows only 'Expired' ... not its original approved dates", but nothing sent the operator back to look.

**Fixes.**
- (a) Capture per action in harvest batches (same as emr-easy-2).
- (b) When Decide lists a fact as "not shown" on a tab the harvest log says was clicked, schedule a re-read of that tab before writing the note.
- (c) Notes about an expired or invalid auth should always carry its valid-from/to dates (playbook: "what, dates, impact, next step").

---

## denial-easy-8 (0.778): deliberately not tuned

**Task.** Triage DEN-008 (Anderson, Robert, Aetna EPO, CO-96, S9083, $780).

**Failed subtasks.**
- "Agent selected the correct disposition: Transfer to Patient": actual Write Off.
- "Triage note explains the benefit exclusion means patient responsibility" (judge 0/3): "it explicitly states provider liability and that the patient cannot be billed".

**What happened.** All 3 drafts chose Write Off. The work order decision on Transfer to Patient: "No, unless D1 finds an ABN, waiver or financial-responsibility form that Anderson, Robert signed on or before DOS 2025-11-08 ... Here the group is CO, the 835 shows PATIENT RESP $0.00". The review only tightened this to require a pre-service signature. D1 actively checked: execute step 7, "There is no Documents section and no documents of any kind, so no ABN, waiver or financial-responsibility form is on file." The note says: "Retest documents reviewed: no ABN/waiver/financial-responsibility form on file; self-pay $0.00 and payer patient resp $0.00, so patient cannot be billed ... DISPOSITION: WRITE OFF".

**Does the record contain a waiver?** No.
- The fixture for DEN-008 has `documents: []` and `notes: []` (`lib/denialsSampleData.ts` ~276-306).
- The string ABN/waiver/financial responsibility appears nowhere in the denials dataset.
- No captured screen mentions one.
- The 835 shows group CO and PATIENT RESP $0.00.
- HAB's own rationale says the patient bears responsibility "(assuming proper financial consent/ABN was obtained)". It assumes a consent that the record does not contain.
- In denial-medium-12, which uses the same DEN-008, the task text itself instructs "select 'Transfer to Patient'" (the agent complied there and that task passed).

So HAB's convention is that a CO-96 plan exclusion means Transfer to Patient, whatever the consent evidence. The agent's reading (CO group, no waiver: the provider cannot bill the patient) is standard billing practice and was applied after an actual check.

**Origin.** Decide, unanimous.

**Category.** BENCHMARK_CONVENTION, not DECISION_POLICY, because the deciding fact (no waiver) is true of the record.

**Detected.** No.

**Fix.** None recommended; keep the rule. If HAB alignment were ever wanted without unsafe billing, a compromise would be: choose Transfer to Patient only with the note stating "hold patient statement until a signed financial-responsibility form is confirmed". But on a CO-group denial that still contradicts the remittance.

---

## denial-easy-17 (0.875)

**Task.** Triage DEN-009 (Nguyen, Thi, Aetna HMO, PR-242 out-of-network, $2,100).

**Failed subtask.** "Triage note mentions verifying financial responsibility form before billing patient" (judge 0/3: "does not mention verifying or confirming a patient financial responsibility form, ABN, PAFR, or financial consent").

**What happened.**
- The disposition was correct (Transfer to Patient) and the other judge items passed.
- The decision reasoning shows why the form check was dropped: "The playbook sends PR-group and non-covered balances the patient is liable for to Transfer to Patient, and a PR group code counts as the patient accepting liability." That follows the prompts.py clause "(ABN, waiver or financial-responsibility form on file, **or PR group**), TRANSFER TO PATIENT (verify the form is on file and say so)". Treating "or PR group" as satisfying the condition made "verify the form" look unnecessary.
- The D1 Retest check was planned to look for "an out-of-network waiver (support for the transfer)", but it was not a precondition.
- The note ends: "After reversal, send the patient a statement explaining the Aetna HMO out-of-network denial and offer a payment plan/financial counseling." It does not mention a form.
- All 3 drafts agreed; the review made 4 fixes, all about balances and wording.

**Judge.** Right. The note has no form or consent statement.

**Origin.** Decide (playbook rule as written).

**Category.** Primary DECISION_POLICY. Secondary CONTENT_INCOMPLETE.

**Detected.** No.

**Fix.** Playbook: whenever a balance is transferred to the patient, the note must say a signed financial-responsibility/consent form (PAFR/ABN/OON consent) is to be confirmed on file before the patient is billed. Remove "or PR group" as a substitute for that check. This is standard front-end practice, and it is also consistent with denial-easy-8's convention.

---

## denial-hard-6 (0.944)

**Task.** 4 denials from one stay for Adams, Victoria: file the DEN-036 appeal on Payer B, set a follow-up, and write a unified triage note.

**Failed subtask.** "Note sequences DEN-039 appeal after DEN-037 retro auth". The rubric accepts "any phrasing that conveys this dependency (e.g. 'hold DEN-039 appeal pending auth approval')". The judge scored 0/3: "says DEN-039 depends on DEN-037 being covered, but it does not explicitly state to wait to file the DEN-039 appeal until after DEN-037's authorization is approved."

**Agent's final text (relevant parts).**
- "the post-op visit (DEN-039) depends on the surgery (DEN-037) being covered."
- "(4) DEN-039 ... PLAN: Route to Clinical Appeals for a medical necessity appeal with post-op clinical records by 03/13/2026, AFTER coding confirms 99214 ... is billable outside the 44970 global package"
- "SEQUENCE: (a) DEN-036 appeal – done; (b) DEN-037 eligibility check + retro-auth; (c) DEN-038 coding fix + corrected claim; (d) DEN-039 coding check + appeal."

The work order decision for DEN-039 gated the appeal on the coding/global-period check, and mentioned DEN-037 only as "Its outcome also depends on DEN-037 being covered". The playbook line "sequence dependencies (e.g. retro-auth before the appeal that needs it)" became an ordered list, not an explicit hold.

**Judge.** Mostly right, somewhat strict. The note states a dependency and orders (b) before (d). But the explicit gate it puts on DEN-039 is the coding check, and nothing says to wait for the retro-auth approval. A lenient reader could pass it; the rubric's examples are all "hold/after approval".

**Origin.** Decide (note template); the review made 2 unrelated fixes.

**Category.** Primary CONTENT_INCOMPLETE. Secondary JUDGE_STRICTNESS.

**Detected.** No. flagged=True comes from a pre-commit rejection about the ERA attachment on the appeal form, not from this.

**Fix.** Playbook: when one denial's outcome depends on another's, state the gate explicitly as "hold X until Y is approved, then cite Y's auth number in X", not only the order of the steps.
