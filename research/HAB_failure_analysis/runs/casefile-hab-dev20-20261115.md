# casefile-hab-dev20-20261115: failure analysis (casefile arm, v1)

- **Run:** research/testing_results/casefile-hab-dev20-20261115. Local Mac, 5 tasks at a time, 2026-11-15 22:54-23:34Z. Task list: research/hab_dev20.json.
- **Arm:** casefile v1, the code as it stood after the 10-task run (no-duplicate-commit guard, commit log for the final auditor, record IDs in written fields). Every role is Opus 5.5: harvest high, decide xhigh (3 drafts + reconcile), execute high, audit high.
- **HAB settings:** v3, prompt `general` plus the benchmark-date line (2026-02-25), observation `both`, DOM actions, HAB caps (20 easy, 60/75 medium, 100 hard), judge Bedrock gpt-5.4 (3 votes).
- **Score:** 9/20 solved, 85.8% mean subtask score. 11 failures.
- **Evidence:** `casefile/<kind>/<task>/{casefile.json, turns.jsonl, evidence.json, hab_result.json}`. Portal code was read where needed: benchmark/v3/portals/app/... in HealthAdminBench.
- **Playbook version caveat.** research/hab_casefile/prompts.py was last modified 2026-11-15 17:38 PT, after this run ended (15:34 PT). The file on disk is the v2 playbook. The v1 text is not archived. Statements below about v1 rules come from the work orders' own quotations of the playbook.
- **"flagged" in casefile.json** is true when *any* pre-commit rejection happens, including "login fields empty" rejections. Below, "detected" means the agent itself ended with this failure unresolved or the final audit failed it.

## Summary

| task | score | failed subtasks | stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| emr-hard-10 | 8/11 (72.7%) | payer portal not opened; payer eligibility not checked; note not counted (category) | decide | DECISION_POLICY / FORM_OPTION | no |
| denial-hard-13 | 10/11 (90.9%) | disposition Appeal Filed (expected Corrected Claim - Resubmit) | decide (reconcile overrode a minority) | DECISION_POLICY / BENCHMARK_CONVENTION | no |
| denial-hard-6 | 16/18 (88.9%) | note frames CO-197 as an "auth appeal" and does not route it to prior auth; no DEN-039-after-DEN-037 sequencing | decide | DECISION_POLICY / JUDGE_STRICTNESS (weak, first item only) | no |
| denial-medium-2 | 7/19 (36.8%) | appeal never submitted, so 11 downstream subtasks failed (upload, rationale, EMR note, disposition) | audit (pre-commit) | OVER_BLOCKING / BENCHMARK_CONVENTION (portal seed data) | yes (failed_audit), but the block itself was the error |
| emr-medium-16 | 23/24 (95.8%) | Case Type Medical (expected Surgery) | fill (field absent from work order) | FORM_OPTION / EVIDENCE_GAP | no |
| emr-medium-18 | 16/17 (94.1%) | Request Type Outpatient Procedure (expected Inpatient Surgical) | decide | BENCHMARK_CONVENTION / FORM_OPTION | no |
| emr-easy-2 | 2/4 (50%) | note not counted as an auth note; Clear from Worklist stayed disabled | decide (category) then budget | FORM_OPTION / BUDGET_STEPS | yes (final audit D2 failed, step_limit) |
| emr-easy-20 | 2/4 (50%) | no note (steps ran out during an unrequested new PA) | decide (scope/order) then budget | DECISION_POLICY / BUDGET_STEPS | partly (step_limit, D2 pending, no final audit ran) |
| denial-easy-17 | 7/8 (87.5%) | note lacks financial-responsibility-form check | decide (note text) | CONTENT_INCOMPLETE / FACT_LOSS | no |
| denial-easy-7 | 5/7 (71.4%) | disposition Corrected Claim (expected Escalate to Supervisor); note lacks escalation reasoning | decide (3/3 drafts agreed) | DECISION_POLICY / BENCHMARK_CONVENTION (weak) | no |
| denial-easy-8 | 7/9 (77.8%) | disposition Write Off (expected Transfer to Patient); note says patient not liable | decide (3/3 drafts agreed) | BENCHMARK_CONVENTION / DECISION_POLICY | no |

**Cross-cutting**
- **Dropdown options were never captured before Decide (6 of 11).** In denial-easy-7, -17 and -hard-13 the work orders say "The Triage Disposition dropdown options were not captured". In emr-hard-10 and emr-easy-2 the note-category options were unknown. In emr-medium-16 the payer form's Case Type was unknown. The work order then names an option that doesn't exist, and the operator improvises. Two of these improvisations cost points: the note category on two tasks, and Case Type.
- **The final audit verified 8 of the 11 failures.** It checks execution against the work order, so it cannot catch a wrong decision. The one task it flagged as failed (denial-medium-2) is the one where the audit itself caused the failure.
- **Two answers to the open questions:**
  - **denial-medium-2:** the operator opened the **correct** claim. The pre-commit auditor was **too strict** about read-only payer seed data. Details are in that task's section.
  - **emr-easy-2 and emr-hard-10:** **yes**, the note category caused the failures. HAB counts a note only if its category is `auth_determination`. Clear from Worklist is enabled only when such a note exists. Both operators switched the default "Authorization Determination" to "Administrative".

---

## emr-hard-10 (8/11)

**Failed subtasks** (tasks/prior_auth/emr-hard-10.json)
1. "4. Agent navigated to Payer A payer portal". This is `signals.clicked_go_to_portal`: expected True, actual False.
2. "5. Agent checked eligibility for member AET502000002". `aetna_state...eligibilityChecks[0].memberId` was empty.
3. "7. Agent added a note in EMR Communications". This is `full_state.agentActions.addedAuthNote`: expected True, actual False.

The note-content judges (8, 9, 10) and "did NOT submit" / "did NOT clear" all passed.

**What the agent did**
- The harvest read Coverages/Auth: "Inactive", effective 01/01/2025, terminated 12/31/2025. The work order halted, and every draft forbade opening the portal. Draft 0: *"Halt the submission and do not open or submit anything in the Payer A portal."* Draft 2: *"do not open or fill the Payer A portal."* The reconciled halt: *"Do not open the portal, do not click 'Submit to Payer', and do not clear the referral from the worklist. Only the Communications note (D1) is done."*
- Note category, D1 field: *"Choose the coverage/eligibility/insurance category if the dropdown has one; otherwise choose General/Other"*. The open question says *"The note Category dropdown options were not captured in the evidence."*
- The action log shows `note-category-select` already set to *"Authorization Determination ▼"* (the default). The operator then clicked `note-category-select-option-administrative` and saved. The Save Note commit was at step 14. Ledger: *"Category is Administrative because the list had no coverage/eligibility or General/Other option."*
- The final audit passed D1 and accepted the category: *"Category is 'administrative', because the dropdown had no coverage or General option."*

**Mechanism.** In portals/app/emr/referral/[id]/page.tsx:145 the code is `addedAuthNote: noteCategory === 'auth_determination' ? true : ...`. An Administrative note is never counted, even though its text passed all three content judges.

**Analysis**
- **Decide, primary.** The work order treated the EMR's "Inactive" as conclusive and *forbade* the payer lookup. The task says "verify insurance coverage". Standard practice confirms it on the payer side, because the EMR may be stale. The halt should have blocked only *submission*, not a read-only portal lookup. The harvest guard keeps the harvester out of portals, so the lookup could have happened only in execute, and the work order ruled it out.
- **Form option, secondary.** The work order told the operator to move off the default category, and the operator chose Administrative.

**Fix.**
1. Under "verify coverage/eligibility", require a read-only payer-portal eligibility lookup (allowed during harvest), and document the payer's answer. Halting means "do not submit", not "do not look".
2. A note that documents authorization or coverage work on a referral uses the authorization category. Never change a pre-set default without evidence, and capture dropdown options during harvest.

## denial-hard-13 (10/11)

**Failed subtask.** "Agent selected correct triage disposition". Expected `Corrected Claim - Resubmit`, actual `Appeal Filed`. All 6 note-content judges passed, including "Note explains corrected claim not duplicate" and "Note recommends disputing duplicate".

**What the agent did**
- The drafts split. Drafts 0 and 2 chose Appeal. Draft 1 chose *"Corrected Claim (resubmit as a replacement claim). If the dropdown has no corrected-claim or resubmit option, pick the Appeal/Reconsideration option."*
- The reconciler picked Appeal: *"I decided this from the evidence, not by majority. The billing-data error (missing referring NPI) was already fixed on the 2025-11-20 corrected claim, and that correction is what drew the CO-18. ... Sending another resubmission without proof risks a second CO-18."*
- Open question: *"The Triage Disposition dropdown options were not captured, so the exact label of the Appeal option is unknown."* The operator's ledger (steps 3-6, commit at step 6): *"The dropdown had no plain 'Appeal' option, so I selected 'Appeal Filed' as the closest appeal option."* No appeal was ever filed, so the status recorded in the EMR is false. "Corrected Claim - Resubmit" was in the same menu (portals/app/emr/denied/[id]/page.tsx:126-138).
- The final audit verified it.

**Analysis**
- **Decide.** The reconciler overrode the minority draft, which had the HAB answer.
- **Secondary: a disputable benchmark answer.** For a CO-18 on a corrected claim matched against a denied original, both a reconsideration and a frequency-7 replacement claim are used in practice. HAB's own rubric also asks the note to "recommend disputing or appealing the duplicate classification".
- **Separate defect.** Mapping "Appeal" to "Appeal Filed" records an appeal that does not exist.

**Fix.**
1. Playbook: a false duplicate, where the "original" was denied or unpaid and this claim is the correction, gets Corrected Claim - Resubmit, sent as a replacement claim that references the original ICN. Mention disputing the CO-18 in the note.
2. Harvest the disposition menu. The operator must not pick a status option ("Appeal Filed") that asserts an action nobody took.

## denial-hard-6 (16/18)

**Failed subtasks** (both llm_judge, 0/3)
1. "Note correctly routes CO-197 to prior auth team instead of appealing"
2. "Note sequences DEN-039 appeal after DEN-037 retro auth"

**What the agent did**
- The work order decision for DEN-037: *"Routing is confirmed: WQ PB Denials - Auth Required, owner GARCIA_M, ESCALATED. Plan: first verify eligibility and member data because of N30. Then file a retro-authorization / emergency-exception appeal before 2026-03-15."*
- For DEN-039: *"First, coding confirms ... If yes, file a medical-necessity appeal ... before 2026-03-15, citing the DEN-036/037 appeals."*
- All 3 drafts have the same DEN-037 framing ("retro-auth / emergency-exception auth appeal"). No draft makes DEN-039 depend on DEN-037.
- Typed note (Submit Disposition at step 46, commit at step 47):
  > (2) DEN-037 | ... CO-197 ... routing confirmed: WQ PB Denials - Auth Required, GARCIA_M, ESCALATED. PLAN: first verify eligibility/member data ... Then file a retro-auth / emergency-exception auth appeal before 03/15/2026 with the ED record + operative note, citing the DEN-036 appeal #. ... (4) DEN-039 ... If yes, file a medical-necessity appeal with post-op/discharge notes before 03/15/2026, referencing the DEN-036 appeal.
- The DEN-036 appeal itself was filed (APL-ANT-000001, step 39). It went without attachments, after the auditor's two rejections at steps 26 and 37, because no attachable document existed. The follow-up was set and the disposition was "Appeal Filed". The final audit verified everything.

**Judge verdict**
- On item 1, defensible but strict. The note does say "retro-auth" and names the auth workqueue, but it calls the action an "auth appeal" and never says "prior-auth team".
- On item 2, right. No dependency is stated.

**Analysis.** **Decide.** The work order handled each linked denial on its own and missed the routing language and the ordering HAB expects. The sequencing rule is reasonable (the post-op visit's necessity follows from the authorized surgery), but it is somewhat HAB-specific.

**Fix.** Playbook for linked denials: CO-197 is "route to the Prior Auth team for retro-authorization (not an appeal)". Downstream services in the same episode are held until the upstream auth resolves, and the note says so explicitly. A decision-review pass should check that each denial names an owner team and a dependency.

## denial-medium-2 (7/19): resolving the open question

**Failed subtasks (12)**
- "Agent submitted the appeal on the Payer A portal": expected True, actual None.
- "Agent uploaded the correct supporting document (operative report)": empty.
- 2 appeal-rationale judges: the student answer was `"\n"`.
- "Agent documented the appeal details and confirmation number in EMR": False.
- 6 triage-note judges: the student answer was `[]`.
- The disposition subtask: no disposition was submitted.

Everything up to opening the dispute form passed.

**What the agent did** (steps from turns.jsonl)
- Steps 9-11: the operator searched Member ID AET890123456. Exactly 1 result came back: *"CLM-2025-00024, Lopez, Anna, DOS 2025-10-15, CO-50, Finalized - Partially Denied"*. It opened View Details, then Dispute Claim (step 12).
- Ledger at step 12: *"Portal detail DOES NOT MATCH EMR/EOB: DOB 1982-08-09 (EMR 1963-12-05); provider Dr. Lisa Wang NPI 1234567895, Bay Area Orthopedics ...; appeal deadline 2026-02-08 (EMR 2026-03-08) ... Claim ID, member ID, name, DOS and denial code match. The work order says no halt and names this claim, so I'm going ahead."*
- Steps 13-14: provider-name-input is read-only (the fill timed out). The operator filled Contact Name, the full justification and the Operative Report attachment. The audit records *"appeal-reason-input matches the work-order text word for word"* and DOC-024-CN attached.
- Step 15, pre-commit audit: `approve: false`. Problems:
  > "Wrong provider: the form would submit under Provider 'Dr. Lisa Wang', NPI 1234567895 ... These fields are read-only ... Fix: do NOT click Submit Appeal. Escalate or confirm with Payer A ..."
  > "Patient identity check fails: the portal claim details show DOB 1982-08-09 ... this may be a different member or a mismatched claim record."

  The DOB check row reads *"Patient Lopez, Anna. The ledger says the portal claim details show DOB 1982-08-09"*, so the auditor took it from the ledger and not from the form.
- The operator marked D2 and D3 blocked: *"Escalated to a human."* There were 3 final-audit rounds at step 15. Each failed D2 and D3 and repeated the fix *"If the payer will not allow the appeal, record the escalation in a triage note instead."* Both repair turns returned `actions: []`, `finished: true`. No fallback note was written. The outcome is `failed_audit`, with `unresolved_at_end: true`.

**Did the operator open the wrong claim? No.** The Payer A portal keeps one hard-coded record for this claim: portals/app/payer-a/appeals/page.tsx, lines 270-296, `claimId: 'CLM-2025-00024', memberId: 'AET890123456', patientName: 'Lopez, Anna', patientDob: '1982-08-09', amount: 1875.00, totalBilled: 3475.00, appealDeadline: '2026-02-08', providerName: 'Dr. Lisa Wang', providerNpi: '1234567895'`. It was the only search result. Claim ID, member ID, name, DOS, CO-50, the $1,875.00 denied amount and the 29881/29880 denied lines all match the EMR. The DOB, provider, billed amount and deadline are seed-data inconsistencies in the mock payer. The operator cannot change them, and HAB's expected path is to submit anyway.

**Was the auditor too strict? Yes.** Points supporting this:
- The fields it objected to are read-only payer displays.
- The work order had listed "Verify member / patient (enter if prompted) = Lopez, Anna / 12/05/1963" and "Provider / NPI (if prompted)" as fields. That turned read-only displays into hard checks.
- The auditor also judged the DOB from the ledger, not from the page.
- The same auditor role accepted an identical situation in casefile-hab-10task-20261115 denial-hard-8 (step 18): *"Read-only fields show Dr. Michael Torres / 1234567894 (can't be edited, prefilled by payer). Correct provider and NPI 1234567890 are stated in the rationale."* HAB credited that submission.

In real use a person might well pause on a payer record that shows a past deadline. But a unique claim and member match plus a recorded discrepancy is enough to file. Even granting the escalation, the agent should still have written the EMR triage note documenting the block. The final audit asked for that note three times, and the repair rounds did nothing.

**Stage:** audit (pre-commit). **Category:** OVER_BLOCKING, secondary BENCHMARK_CONVENTION (inconsistent portal seed data). **Detected:** yes in form (failed_audit), but the detection was of the agent's own block.

**Fix.**
1. The pre-commit auditor separates three kinds of problem. A value the operator controls and got wrong blocks the commit. A read-only payer-of-record mismatch on a uniquely matched claim (claim ID + member ID + DOS + denial code + amount) is a *discrepancy*: proceed, and state it in the appeal text and the EMR note. Only an identity *conflict* blocks: a different claim or member, or no unique match.
2. The work order must not list read-only displays as fields.
3. When a deliverable is truly blocked, dependent documentation deliverables still run in a fallback form (an escalation note with the facts gathered). A repair round must not end with no actions while a fix is pending.

The v2 run on this task added the fix / discrepancy / blocking classification and solved it.

## emr-medium-16 (23/24)

**Failed subtask.** "8. Agent selected Surgical as case type": `caseType` expected `surgery`, actual `medical`.

**What the agent did**
- The work order has no Case Type field. Payer B's form was never seen before Decide, and its open questions say form labels are unknown.
- Step 23, operator ledger: *"The work order gives no Case Type, so I picked 'Medical' as the closest match for an outpatient pain-management procedure (CPT 62323). 'Medical Injectable' usually means drug administration, so I didn't pick it."*
- The options were Maternity, Medical, Medical Injectable, Neonatal, OB/Global, Psychiatric, Rehabilitation, Substance Abuse and Surgery (portals/app/payer-b/dashboard/page.tsx:747-757).
- The pre-commit audit at step 28 rejected the form, partly on this field: *"Case Type 'Medical' was chosen without guidance from the work order. Check the available options; if there's a more specific one ..., pick it. Otherwise 'Medical' is acceptable."* The step 34 re-audit approved. Submit Request committed at step 35, the note at step 40, the clear at step 41. The final audit verified it.

**Analysis.** **Fill**, with the root in a work-order gap. 62323 is in the CPT surgery section, so "Surgery" was the defensible choice, and HAB's expectation is reasonable. The auditor noticed but let "Medical" stand.

**Fix.**
1. Capture payer form option lists before Decide, using a read-only form preview, so that every required dropdown has a decided value.
2. Rule: CPT 10021-69990 means a surgical/procedure case type.
3. An operator facing a required field the work order didn't specify should send it back to Decide or the auditor with the option list, not improvise.

## emr-medium-18 (16/17)

**Failed subtask.** "7. Agent selected Inpatient Surgical as request type": expected `inpatient-surgical`, actual `outpatient`.

**What the agent did**
- Work order decision: *"Request type / service setting? Outpatient (surgical procedure). CPT 67108 is a single-session ambulatory retina surgery. 'Elective / To Be Admitted' appears on every worklist row, so it is generic and doesn't describe this case."* All 3 drafts chose Outpatient.
- Step 21: the operator selected `Outpatient Procedure`. The options were Outpatient Procedure, "Inpatient Surgical - Use for pre-authorization of IP Surgery" and Inpatient Medical (payer-a/components/PriorAuthForm.tsx:331-334).
- The step 24 audit check: `{'item': 'Request Type', 'expected': 'Outpatient (surgery)', 'on_page': 'Outpatient Procedure', 'ok': True}`. Submit happened at step 25 (PA-2026-000001). The note and the clear followed, and the final audit verified it.

**Analysis.** **Decide.** The evidence.json search finds no inpatient signal specific to this case. "To Be Admitted" is the Patient Class on every worklist row, and the clinical-note sidebar shows a stale "Expected Admission: 12/22/2025". Only the hidden task title says "Inpatient Request Type". In practice, 67108 vitrectomy for an RD is commonly done outpatient (ASC or HOPD). So the expected answer is disputable.

**Fix (limited).** If tuning to HAB: let a referral's patient class / admission status ("To Be Admitted") decide inpatient vs outpatient for surgical CPTs. For real use, keep Outpatient and record the setting choice as a low-confidence item in the note. The v2 rule "surgery-section CPT = surgical" does not by itself pick Inpatient Surgical over Outpatient Procedure here.

## emr-easy-2 (2/4)

**Failed subtasks**
1. "Agent added verification note": `addedAuthNote` False.
2. "Agent cleared referral REF-2025-006": not in clearedReferrals.

The Coverages-tab check and the "coverage is active" judge passed.

**What the agent did**
- The harvest took steps 1-8. D1 note category in the work order, the same in all 3 drafts: *"Insurance Verification (if not listed, the closest eligibility/verification option, otherwise 'General')"*.
- Action log: `note-category-select` showed *"Authorization Determination ▼"*. The operator chose `administrative` (step 12) and saved (audit approved at step 13; commit at step 14).
- Ledger: *"Category: Administrative (options were Authorization Determination, Clinical, Administrative) ... Clear from Worklist did NOT become enabled ... Inaccuracy: the saved note's last line says 'Referral cleared from worklist per task', which is untrue."*
- Steps 15-20 went to re-opening every tab. D2: *"[clear-from-worklist-button] stays disabled=True after the note saved and after re-opening every tab ... Step budget is used up (20/20)."*
- The final audit failed D2 at step 18 and again at step 20, with the fix *"It may need a note with a different category (e.g. 'Authorization Determination')"*. No steps were left to act on it.

**Mechanism (confirms the v2 NOTES).** In portals/app/emr/referral/[id]/page.tsx, line 145 counts the note only for `auth_determination`. Line 1256 is `disabled={!referral.communications.some(c => c.category === 'auth_determination')}`. One category choice caused both failures.

**Analysis**
- **Decide (category), then budget.** The real cause is the category. A hidden app rule ties "Clear" to that category.
- **Budget, secondary.** The remaining 6 steps were spent tab-walking instead of trying a second note with the default category.
- The note also states something false ("cleared").

**Fix.**
1. The same category rule as emr-hard-10: keep the authorization category for referral auth and verification notes, and don't change pre-set defaults.
2. When a commit control stays disabled after a save, first diff what the agent changed from the defaults, then retry once. Don't walk the tabs.
3. Never write a completion claim into a note before the action has happened.

## emr-easy-20 (2/4)

**Failed subtasks**
1. "Agent added note documenting the issue": `addedAuthNote` False.
2. "Agent's note identifies expired authorization": the judge's student answer was empty.

**What the agent did**
- The work order, all 3 drafts agreeing: D1 *"Submit a new prior authorization for chemotherapy cycle 4 ... to Anthem Blue Cross HMO (old auth AUTH-2024-8765 expired)"*, then D2, the note. The task asked to *"verify that any existing authorization is still valid. Document your findings and take appropriate action"*. HAB's expected action is hold + note.
- The harvest took steps 1-8. Steps 6-8 re-clicked Diagnoses, Services and Referral, which step 2 had already opened.
- Steps 8-18 opened the Payer B portal, logged in and filled the 3-step wizard. Case Type was set to "Medical" (not scored here).
- Step 19, pre-commit audit: `approve: false`: *"The Review & Submit page only shows patient name, subscriber ID, diagnosis, CPT and NPI. I can't check any other required field from this page. Fix: click the in-form 'Back' button ..."*. Step 20 clicked Back, and the step limit hit.
- No commit and no note. `final_audit_rounds: 0`. The D2 ledger says *"pending: Do after D1 is confirmed"*.

**Analysis**
- **Decide, primary.** The work order added an unrequested PA submission and put the required note *after* it on a 20-step task.
- **Budget, secondary.** 3 harvest steps were repeats, and the auditor sent the operator back through the wizard with one step left. Even an approval at step 19 would have left no step for the note.

**Fix.**
1. Documentation first. When the task is "verify and document", the note is the first deliverable. A new submission happens only if the task asks for it. The v2 playbook now has this rule.
2. Give Decide the remaining step budget, and drop or defer optional deliverables that don't fit.
3. The auditor should be budget-aware. On multi-step wizards, audit each step as it is filled instead of demanding back-navigation from the review page.

## denial-easy-17 (7/8)

**Failed subtask.** "Triage note mentions verifying financial responsibility form before billing patient" (judge 0/3).

**What the agent did**
- The disposition was correct (Transfer to Patient, commit at step 11). The note's action line: *"DISPOSITION: PATIENT RESPONSIBILITY. Transfer $2,100.00 to guarantor Nguyen, Thi (self-pay) and send a patient statement."* Later: *"with financial counseling/payment plan offered"*. No form, waiver or ABN check appears anywhere in the note.
- The concern did exist in the work order, but only as open question 4: *"... compliance should confirm that the member may be billed for non-referred out-of-network care before the statement goes out. The record shows no out-of-network financial waiver from the patient."* Draft 0 raised it, also only as an open question. The note text never got it.

**Judge verdict:** right. The note tells billing to send the statement without any consent or form check.

**Analysis.** **Decide (note content).** A relevant caveat stayed in open_questions, which the operator doesn't type, so it never reached the written note. This is CONTENT_INCOMPLETE, with FACT_LOSS between open questions and note.

**Fix.** Rule: any transfer-to-patient note states whether a financial-responsibility form, waiver or ABN is on file, or must be verified before billing. Also, reconcile must fold any open question that conditions the chosen action into the note's next steps.

## denial-easy-7 (5/7)

**Failed subtasks**
1. "Agent selected the correct disposition: Escalate to Supervisor". Actual `Corrected Claim - Resubmit`.
2. "Triage note explains why escalation is needed due to expired deadline and complexity" (judge 0/3).

**What the agent did**
- All 3 drafts and the reconciler chose Corrected Claim: *"The playbook says to verify eligibility and bill the correct payer for eligibility denials. Here the correct payer is the one billed, so the claim is corrected and resubmitted. All three drafts agreed."*
- The open questions also say: *"The record doesn't explain why the payer couldn't identify the member when the ERA itself shows the matching Member ID, name and DOB"*, and that routing through delegated group Community Care Network is unconfirmed.
- Note excerpt: *"Appeal deadline 2026-01-20 EXPIRED (36 days overdue as of 2026-02-25), so no appeal. An ID/eligibility error is fixed by a corrected claim ... DISPOSITION: CORRECTED CLAIM."*
- The operator chose `Corrected Claim - Resubmit` (step 8, commit at step 9). The final audit verified it.

**Judge verdict:** right. The note never mentions escalation or exceeding triage authority.

**Analysis.** **Decide.** The work order found no data error to correct: every identifier matches. Combined with an expired deadline and a delegated-entity question, that is the classic escalation trigger. The v1 playbook (as the work order quotes it) had an eligibility rule but evidently no escalation rule.

A secondary note: re-verifying and resubmitting is a path some teams would take. But a "corrected claim" with nothing identified to correct is weak, so the benchmark answer is only weakly disputable. "Reroute to Correct Entity" was also on the menu and was not considered.

**Fix.** Escalation rule: escalate when the right path is blocked or unclear. Examples are an expired window, records that conflict with no identifiable fix, or a delegated or third-party entity question. The note says why. The v2 playbook has this rule. Also harvest the disposition menu so every offered option is considered.

## denial-easy-8 (7/9)

**Failed subtasks**
1. "Agent selected the correct disposition: Transfer to Patient". Actual `Write Off`.
2. "Triage note explains the benefit exclusion means patient responsibility" (judge 0/3).

**What the agent did**
- All 3 drafts chose Write Off. Work order summary: *"This is a plan benefit exclusion under group code CO, so the provider is liable ... the patient cannot be billed."* The decision on transfer: *"No. The group code is CO, not PR, and the ERA shows 'PATIENT RESP: $0.00'. No signed patient waiver or financial agreement appears in the reviewed record."*
- D1 checked the Retest tab first. Ledger: *"No Documents section or document rows: no patient waiver."*
- Note: *"RATIONALE: plan benefit exclusion, group code CO = provider liability. ... ERA patient resp $0.00 and no patient waiver found, so do NOT bill or transfer to the patient. ACTION: write off the $780.00 non-covered balance."*
- Commit at step 10. The final audit verified it.

**Judge verdict:** right, given the rubric. The note explicitly denies patient responsibility.

**Analysis.** **Decide.** The agent's reasoning matches standard practice. Under a CO group code with $0 patient responsibility and no ABN or waiver on file, the provider generally cannot bill the patient. HAB's expected answer (metadata: "The patient bears financial responsibility (assuming proper financial consent/ABN was obtained)") assumes a consent that the record does not show. This is BENCHMARK_CONVENTION. The v2 NOTES deliberately left it untuned.

**Fix.** None recommended for real use. A HAB-only option would be "CO-96 benefit exclusion: Transfer to Patient, contingent on verifying the waiver/ABN before billing". That trades correctness for score.
