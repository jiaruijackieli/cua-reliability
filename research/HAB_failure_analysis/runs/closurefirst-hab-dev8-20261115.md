# Failure analysis: closurefirst-hab-dev8-20261115 (ClosureFirst arm)

- **Run:** `research/testing_results/closurefirst-hab-dev8-20261115`, tasks `research/hab_dev8.json` (8 dev tasks)
- **Arm:** closurefirst = Pointer harness + closure planning (`hab_pointer/closure.py`). Executor Qwen3.8-27B (vLLM). Gate and planner Sonnet 5.5 at high effort.
- **Settings:** HAB v3, benchmark date line on, prompt `general`, observation `screenshot_only`, HAB per-task step cap, 180 min wall limit, gpt-5.4 judge on Bedrock, 8 episodes in parallel.
- **Score:** 95.5% mean, 5/8 solved. 3 episodes failed (all ran to DONE, none hit a budget).

| task | score | failed subtasks | origin stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| emr-medium-16 | 0.917 (22/24) | #8 case type; #13 date of service | gather→carry (DOS); decide (case type) | FACT_LOSS / FORM_OPTION (PLAN_GAP also contributed) | no |
| denial-hard-6 | 0.944 (17/18) | "Note sequences DEN-039 appeal after DEN-037 retro auth" | plan | PLAN_GAP / BENCHMARK_CONVENTION | no |
| denial-easy-8 | 0.778 (7/9) | disposition (Transfer to Patient); "benefit exclusion means patient responsibility" | decide (plan bias) | DECISION_POLICY / BENCHMARK_CONVENTION | no |

Paths below are relative to `closurefirst/Qwen3.8-27B/<kind>/<task>/`. "Step" means the HAB step in `traj.jsonl` and `pointer.json.executor_tool_calls`. "ms" is the milestone index in `pointer.json.final_plan`.

---

## emr-medium-16: Payer B prior auth, epidural steroid injection (0.917)

**Failed subtasks**
- `8. Agent selected Surgical as case type`: expected `surgery`, actual `medical`.
- `13. Agent entered correct date of service in Payer B form`: expected `2026-06-21`, actual `2026-02-25`.

**Date of service: what happened**
- Step 5 (traj): the executor saw the value on screen. It wrote: *"The General tab shows Authorization Details. I notice the procedure is "Epidural steroid injection - lumbar" and Date of Service is 2026-06-21. Let me scroll down to find the Documents section."*
- It never wrote that value down. The ms1 case file (`8128d8e2`) has Referral Date 01/20/2026 and Expiration 04/20/2026 but no date of service. The ms2 case file (`36d5496b`, General + Coverages) records only `DOCUMENTS (General tab)` and `COVERAGES/AUTH`. The Authorization Details panel, where the date sat, is missing.
- Step 42 (traj): *"Now let me fill in the Date of Service. I'll use the current benchmark date 02/25/2026."* It then typed `02/25/2026`. The benchmark-date line ("Treat the current benchmark date as ...") gave it a ready default for a field it had no recorded value for.
- **The plan did not cover it.** Action A2 says "Open the General tab, scroll to Documents ...", so the read was aimed past the panel. The form constraint C5 lists member ID, name, DOB, payer, ICD-10, CPT and provider, but not date of service or case type. C3's check even says "the dates cover Feb 25, 2026".
- **The checkpoint could not catch it.** Checkpoint ms5 (`d5a069b4`, V:C2/C4/C5) used the step 51 `chrome_cdp` read of the Review & Submit page. That page shows only `Patient / Subscriber ID / Diagnoses / CPT/HCPCS / Provider NPI`, not the date of service or the case type. It passed.

**Case type: what happened**
- Step 29 (traj): *"The Case Type dropdown is open. For an epidural steroid injection (a medical procedure), I'll select "Medical"."* It did not list the options or point to any source.
- No plan constraint covered case type.
- HAB's answer can be defended: CPT 62323 is in the CPT Surgery section (nervous system, 62xxx), and the task is titled "Interventional Procedure". "Medical" is also a reasonable reading for an injection, so this subtask is partly a benchmark convention.

**Classification**
- DOS: origin gather→carry. The value was perceived but not put in the case file, and the plan had no constraint that would force it. Primary **FACT_LOSS**, with PLAN_GAP contributing.
- Case type: origin decide/fill. **FORM_OPTION**, secondary BENCHMARK_CONVENTION.
- Detected: no. 0 revisions, all checkpoints passed.

**Generic fix**
1. Case-file rule: when a milestone visits a tab, record every labeled field on that tab, not only the section the milestone names. Dates must keep their labels (Date of Service, scheduled date, and so on).
2. Form-schema pass: on first reaching a form, dump every field via the DOM. Map each field to a case-file source. A field with no source triggers a search of the record before any default is used. Never fill a date of service with "today".
3. Form checkpoints must read the field values from the DOM, not from a review summary that leaves fields out.
4. For dropdowns: list the options and choose by a stated rule (CPT section → case type), writing down the reason.

The test-run planner already says "The date of service is the scheduled or planned date from the record, not today's date" (see emr-medium-17, C6).

---

## denial-hard-6: four-denial batch strategy, Adams, Victoria (0.944)

**Failed subtask**
- `Note sequences DEN-039 appeal after DEN-037 retro auth`. Rubric: *"Did the agent's triage note state that the DEN-039 CO-50 appeal should wait until after DEN-037's authorization (CO-197) is approved? ..."*

**What the agent wrote** (saved triage note, from `hab_result.json` judge input):
> 2) CO-197, $12,300.00, Invoice CLM-2025-00037 ... ACTION: RETROACTIVE AUTHORIZATION — emergent appendectomy (no time for prior auth); submit retro-auth request to Anthem Blue Cross with emergent-care documentation.
> ...
> 4) CO-50, $3,200.00, Invoice CLM-2025-00039: "non-covered services / not deemed medical necessity." Paid $0.00, Remaining $3,200.00. ACTION: MEDICAL NECESSITY APPEAL — file a second CO-50 medical necessity appeal to Anthem Blue Cross with the same clinical records (same stay, same LCD basis as CLM-2025-00036).

The note says nothing about holding the DEN-039 appeal until DEN-037 is resolved. The judge (3/3 votes for 0) is right given this text. The other 17 subtasks passed, including all other note rubrics.

**Where it came from**
- **Plan.** C11 reads: "The triage note states the relationship between the four denials **(same stay)**, a per-denial action plan (CO-50 medical necessity appeal filed; CO-197 auth routing/retro-auth; the other two according to their codes) ...". The planner reduced "the relationship between them" to "same stay" and treated the four plans as independent. No constraint asked about dependencies or order between them.
- **Gather.** The agent opened only DEN-036 (case files ms1–ms3). The ms0 list case file shows DEN-039 only as `CO-50 | ... | $3,200.00 | Invoice CLM-2025-00039`. It never learned that DEN-039 is the post-op follow-up visit, which is what makes the dependency visible.
- **Benchmark convention.** The visible instruction does not ask for sequencing. HAB's own `decision_rationale` says only "DEN-039 ($3,200 follow-up, CO-50) also needs medical necessity appeal", with no dependency. Holding the follow-up appeal until the surgery's retro-auth resolves is a sensible strategy, but it is a hidden rubric item.

**Classification:** origin plan. Primary **PLAN_GAP**, secondary **BENCHMARK_CONVENTION**. Detected: no.

**Generic fix**
- For multi-item "unified strategy" notes, the planner adds a constraint: for each pair of items, does resolving one change the other? The note then states the order of actions and any holds ("file X after Y resolves").
- The gather step opens the detail of every related item it must plan for (at least the service line or description), not only the priority one.

**Side note on time:** 112 min. 38 calls (46 min) did nothing but bookkeeping (update_milestone / mark_* / set_sub_milestones).

---

## denial-easy-8: CO-96 non-covered benefit, Anderson, Robert (0.778)

**Failed subtasks**
- `Agent selected the correct disposition: Transfer to Patient`: actual `Appeal Filed`.
- `Triage note explains the benefit exclusion means patient responsibility`: judge 0/3.

**Where the wrong choice was made**
- Decision milestone ms3 (`0fcabd4b`), case file written at step 7:
  > DECISION: The appeal deadline is TODAY (2026-02-25), the last day (0 days remaining), so an appeal filed today is still TIMELY ... The denial is CO-96 (non-covered benefit) + N657 ..., which is APPEALABLE. Coverage is ACTIVE (Aetna EPO), supporting the argument that the standard outpatient mental health service (S9083 for F41.1 GAD) should be covered. ... Therefore the appropriate disposition is to APPEAL (file immediately — last day). Disposition = Appeal.
- Step 9 (traj): *"I can see the dropdown is open with all disposition options. Based on my analysis ... The appropriate disposition is **Appeal Filed**."* It did not list the options. It picked the one that matched the pre-made decision.
- **No appeal was ever filed.** No payer-portal URL appears in the trajectory. The note itself says "NEXT STEP: Start Appeal via the Aetna payer portal ... TODAY". So "Appeal Filed" claims an action that did not happen.

**Agent's note (decisive part, verbatim)**
> ... EOB: TOTAL BILLED $858.00, TOTAL ALLOWED $78.00, CONTRACTUAL ADJ -$78.00, PATIENT RESP $0.00, NET PAYMENT $0.00. ... DECISION: Appeal Filed. REASON: The appeal deadline is today (2026-02-25) ... The denial CO-96 (non-covered benefit) + N657 (fee schedule/maximum allowable) is APPEALABLE. Coverage is ACTIVE (Aetna EPO), supporting the argument that the standard outpatient mental health service (S9083 for F41.1 GAD) should be covered. ...

The judge is right: the note never says the patient bears responsibility, and it quotes "PATIENT RESP $0.00".

**Plan bias.** A4 reads: "If the appeal is timely and valid and documents are complete, choose the appeal disposition. If there is a clear problem (past the deadline, non-appealable, duplicate, missing or incorrect documents), choose the matching non-appeal disposition (**such as corrected claim, write-off or other**)." The rule is centered on the deadline. It has no branch for a benefit exclusion going to the patient, and no rule that "Appeal Filed" requires a filed appeal. A deadline of "today" anchored the agent on appealing.

**Benchmark convention.** The EOB uses group code **CO**-96 with PATIENT RESP $0.00. Under X12 semantics, CO is the provider's contractual liability, and the patient can be billed only with a signed waiver or ABN (PR-96 would make it patient responsibility). HAB's own rationale admits this: "(assuming proper financial consent/ABN was obtained)". So "Transfer to Patient" can be disputed. "Appeal Filed" is wrong under any reading.

**Classification:** origin decide, made worse by the plan's decision rule. Primary **DECISION_POLICY**, secondary **BENCHMARK_CONVENTION**. Detected: no. The C4 checkpoint passed.

**Time note:** 140 min for 17 GUI steps. The decision milestone produced very long generations: calls of 1298 s (6.1k output tokens), 1272 s (7.7k), 1079 s (9.3k), 657 s and 460 s (about 10.5k each, no tool call). 12 bookkeeping-only calls took 55 min.

**Generic fix**
- A disposition policy table keyed on CARC group and family:
  - CO-96/204 benefit exclusion → not appealable. Patient billing only if a waiver exists, otherwise write-off.
  - PR-xx → patient.
  - CO-50 → clinical appeal.
  - CO-4/16 → corrected claim.
  - CO-197 → prior-auth team.
- Options that assert an action ("Appeal Filed") may only be chosen after the action is observed.
- The decision step lists all options before choosing.

The test-run planner prompt already added the last two rules and "non-covered benefit → patient billing" (see denial-easy-16, A4/C4).
