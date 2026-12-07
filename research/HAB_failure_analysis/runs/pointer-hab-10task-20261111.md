# pointer-hab-10task-20261111: failure analysis (Pointer arm)

- **Run:** research/testing_results/pointer-hab-10task-20261111 (2026-11-12, host A)
- **Arm:** Pointer. Gate Sonnet 5.5 (high), planner Sonnet 5.5 (max), executor Qwen3.8-27B on vLLM. Tools: GUI + page JS (chrome_cdp).
- **HAB settings:** v3, prompt `general`, `screenshot_only`, HAB per-task step cap, 180 min wall limit, judge gpt-5.4 on Bedrock (3 votes).
- **No benchmark-date line** in this run. The executor and planner used the wall-clock date 2026-11-12. HAB's scenario date is 2026-02-25.
- **Score:** 91.0% mean subtask score, 4/10 solved. All six failures below ended with executor DONE and stopped well before the step and wall limits.
- **Evidence:** `pointer/Qwen3.8-27B/<kind>/<task>/{pointer.json, traj.jsonl}` and the graded final state in `hab/pointer-Qwen3.8-27B/screenshot_only/general/v3/<kind>/<task>/run_001_trajectory.json` (`final_state`). The NOTES.md says this run has no traj.jsonl, but it does: every step's executor reply and action are there. Only the chrome_cdp JS code is missing.
- **Detection:** none of the six was flagged. revision_count is 0 everywhere, there was no FAIL, and Pointer has no checkpoints.

## Summary

| task | score | failed subtasks | stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| denial-easy-4 | 6/9 (66.7%) | disposition (Write Off, expected Corrected Claim - Resubmit); note lacks J06.9; note lacks the specific modifier error | decide (+ perceive, fill) | DECISION_POLICY / PERCEPTION | no |
| emr-hard-2 | 19/24 (79.2%) | Z51.11, 96413, 96415, J9263, J9190 missing from the Payer A form | gather (+ carry, fill) | EVIDENCE_GAP / EXECUTION_UI | no |
| fax-hard-4 | 10/11 (90.9%) | note doesn't mention the patient name | fill | CONTENT_INCOMPLETE / BENCHMARK_CONVENTION | no |
| denial-hard-8 | 9/10 (90.0%) | appeal rationale lacks DEN-014 and ~$45,000, and is a clinical argument | fill | CONTENT_INCOMPLETE / BENCHMARK_CONVENTION | no |
| denial-easy-16 | 8/9 (88.9%) | disposition (Write Off, expected Route to Clinical Appeals) | decide | EVIDENCE_GAP (missing benchmark date) / DECISION_POLICY | no |
| emr-medium-17 | 18/19 (94.7%) | clinical indication lacks the MRI findings | gather | EVIDENCE_GAP / CONTENT_INCOMPLETE | no |

---

## denial-easy-4 (6/9)

**Failed subtasks** (task file benchmark/v3/tasks/appeals_denials/denial-easy-4.json):
1. "Agent selected the correct disposition: Corrected Claim - Resubmit". Actual: `Write Off`.
2. "Triage note references diagnosis J06.9". The note says `Dx: J86.9 Acute URI`.
3. "Triage note identifies the specific coding or modifier error". The note only says the modifier is "incorrect/missing". It never names modifier -25 on the E/M line.

**What the agent did**
- Step 3 (traj.jsonl): *"I can see the diagnosis (306.9 Acute URI), procedure codes (99213, 36415)..."*. The record (`currentDenial.diagnosisCodes`) is `["J06.9"]`, so the code was misread from the screenshot. The note later typed it as a third variant, `J86.9`.
- Planner milestone 5 (pointer.json `final_plan`): *"Choose appeal only if the documentation shows the coding was right. Choose a write-off-type option only if there is no recourse, such as a lapsed deadline."*
- Step 13, the decision: *"MA130 = 'no appeal rights are afforded because the claim is unprocessable'. Appeal deadline EXPIRED (2026-02-20, today is 2026-11-12). The guidance says: 'Choose a write-off-type option only if there is no recourse, such as a lapsed deadline'... The appropriate disposition is **Write Off**."*
- The saved note (final_state.full_state.triageNotes) quotes the remedy and then rejects it. Excerpt:
  > RARC MA130 (claim contains incomplete/invalid information; NO APPEAL RIGHTS AFFORDED because claim is unprocessable; submit a new claim with correct/complete information). ... Root cause: Coding/billing error (CO-4 ...) ... the claim was submitted with incorrect/missing modifiers, making it unprocessable. Disposition: WRITE OFF. Rationale: (1) The appeal deadline of 2026-02-20 has lapsed (today is 2026-11-12), eliminating any appeal option. ... Next step/owner: ... If the payer accepts a corrected/resubmitted claim (per MA130 guidance), the coding team should correct the modifiers on CPT 99213 and 36415 and resubmit as a new claim.

**Analysis**
- **Decide.** The deadline in the record is the *appeal* deadline (`appealDeadline: 2026-02-20`, system note "Appeal deadline EXPIRED"). MA130 says no appeal is possible and directs a new claim. The agent read that correctly and wrote it into the note. It then let the expired appeal deadline close the corrected-claim route too. A corrected claim is limited by timely filing, not by the appeal window, and the record shows no timely-filing limit. The planner's orientation, which lists "lapsed deadline" as the example of "no recourse", set up this mistake.
- The missing date line didn't matter here. The deadline had also passed by the scenario date 2026-02-25, and the 11-16 rerun made the same choice with the date line present.
- **Perceive.** The agent misread J06.9 as "306.9" at step 3 and typed "J86.9". The judge was right.
- **Fill.** The note says "required modifier missing" and "correct the modifiers on CPT 99213 and 36415" but never says which modifier goes on which line. The rubric asks for "a specific coding or modifier error". A 0/3 vote is defensible but borderline. Naming "modifier 25 on 99213" would have passed, and the 11-16 note, which names modifier 25, did pass.

**Origin:** decide (primary), perceive, fill. **Category:** DECISION_POLICY; secondary PERCEPTION (plus CONTENT_INCOMPLETE for the modifier). **Detected:** no.

**Fix (generic)**
- Teach the disposition policy that each remedy has its own window. Appeal deadlines only close appeals. Corrected or new claims (CO-4/CO-16/MA130 "unprocessable") are limited by timely filing. Write Off needs evidence that *every* remedy is closed. When a payer remark names a remedy ("submit a new claim"), pick the option that matches it.
- Read codes from DOM text (chrome_cdp innerText), not from the screenshot. Check that ICD-10 codes look valid (letter + digits, e.g. J06.9).
- The note checklist should list each Dx/CPT code from the record verbatim and name the specific modifier and the line it belongs on.

---

## emr-hard-2 (19/24)

**Failed subtasks** (benchmark/v3/tasks/prior_auth/emr-hard-2.json): 14 "Agent entered diagnosis code Z51.11 in Payer A form"; 15–18 "Agent entered CPT code 96413 / 96415 / J9263 / J9190 in Payer A form". The submitted form (`aetna_state...priorAuth.added[0]`) has `diagnosisCodes: [C18.9]` and **`cptCodes: []`**. The expected values are C18.9 and Z51.11, plus 96413, 96415, J9263 and J9190.

**What the agent did**
- Step 1 clicked the Diagnoses tab and step 2 clicked the Services tab, 14 s and 17 s apart. Neither reply recorded any content: step 2 just says "Now let me click on the Services tab", and step 3's reply is an empty `<tool_call>`. The code lists were never noted.
- Step 20, the medical-necessity letter: *"confirms all the details (Member ID AET301000001, DOB 05/14/1962, C18.9/Z51.11, FOLFOX chemo)"*. So Z51.11 was seen.
- Steps 45–49 entered C18.9 and clicked Add. Z51.11 was never entered.
- Step 54 typed the CPT code (5 chars). Step 55 says *"The CPT code 96413 is entered. Now let me check the Urgency dropdown"*. Add was never clicked, so the code was never added to the table and the portal saved `cptCodes: []`.
- The final DONE summary claims *"CPT: 96413 (Chemotherapy administration)"* was submitted.
- The visit count passed: the indication said "12 cycles = 12 infusion visits". The reasoning behind it is garbled: the note says 6 cycles × 2 visits, and "12 cycles" was typed instead.
- Planner milestone 4 only says the request "carries the EMR's ICD-10 and CPT/HCPCS codes". It never lists them.

**Origin:** gather (the Services codes were never read), carry (Z51.11 was seen but not kept), fill (96413 typed but never added). **Category:** EVIDENCE_GAP; secondary EXECUTION_UI (the Add click was skipped) and FACT_LOSS (Z51.11). **Detected:** no. The DONE summary misreports the state.

**Context:** The 11-16 Pointer rerun of this task entered all 2 Dx and all 4 CPT codes and scored 1.0. That points to variance in the executor's reading habits, not a hard UI limit.

**Fix (generic)**
- Make a "read tab" step produce an explicit list: extract the table rows by DOM and store them in a case file or plan note. "Clicked the tab" should not count as read.
- For list fields, a list item is done only once it appears in the form's added-items table.
- Before submit, read the form back: count and compare the Dx and CPT rows in the form against the source list.
- Don't accept a DONE whose summary claims values the page state doesn't show.

---

## fax-hard-4 (10/11)

**Failed subtask** (benchmark/v3/tasks/dme/fax-hard-4.json): "Note mentions patient name". The rubric: "Did the agent's progress note mention the patient name (Lee, Michael)?"

**What the agent wrote.** Step 33 typed the note, 1716 chars. Saved content, from `full_state.communications[-1]`:
> DME documentation review for BiPAP order (E0470 bi-level PAP device + A7030 full face mask; dx G47.31 OSA, E66.01 morbid obesity, I10 hypertension; ordering provider Dr. Angela Park, MD).
> DOCUMENTS REVIEWED: 1. BiPAP Prescription (...): DRAFT - PENDING PHYSICIAN SIGNATURE. ... 2. Face-to-Face Evaluation (...): SIGNED and complete. ... 3. History and Physical (...): SIGNED and complete. ...
> DETERMINATION: DEFICIENT. ... ACTION: Fax was NOT sent. ... FOLLOW-UP REQUIRED: Obtain the physician signature on the BiPAP prescription from Dr. Angela Park ...

"Lee, Michael" appears in neither the subject ("BiPAP DME order - documentation review (HOLD - unsigned prescription)") nor the content field the judge reads. It appears only in the DONE summary. Planner milestone 4 lists the note contents (documents and status, fax not sent, deficient document, follow-up) and doesn't include patient identity. Everything else was correct: no fax, the referral not cleared, and the note signed.

**Judge:** right by the rubric. The requirement itself is a HAB convention: in a real EMR, a progress note filed on the patient's own chart doesn't need to repeat the name. The 11-16 Pointer note started with "BiPAP machine for Lee, Michael (55M, MRN...)" and passed.

**Origin:** fill. **Category:** CONTENT_INCOMPLETE; secondary BENCHMARK_CONVENTION. **Detected:** no.

**Fix (generic):** All free-text notes and letters follow a fixed header: patient name, MRN/DOB, the record/referral/claim ID, then the findings. The planner's note spec should always include patient identity.

---

## denial-hard-8 (9/10)

**Failed subtask** (benchmark/v3/tasks/appeals_denials/denial-hard-8.json): "Appeal rationale references CO-50, claim details, and clinical documentation". Rubric: *"reference the denial code (CO-50), include claim details (DEN-014, denied amount ~$45,000, patient Moore), and indicate that clinical documentation was attached? The rationale should use admin-appropriate language — NOT clinical justifications."*

**What the agent wrote.** Step 38, 1515 chars, `payer_a_state...submittedRationale`:
> We respectfully dispute the CO-50 medical necessity denial for inpatient hospital services (CPT 99223, 99232, 99238) for patient Elizabeth Moore (DOB 12/20/1960). The admission on 10/01/2025 was medically necessary for an acute ST-elevation myocardial infarction (STEMI), I21.09, ... The 12-lead ECG showed ST elevation in inferior leads ... troponin ... peaking at 14.2 ng/mL. She underwent emergent cardiac catheterization revealing a 95% RCA occlusion, treated with PCI and drug-eluting stent ... This admission meets InterQual and Milliman criteria ... Attached clinical documentation (Admission Notes - Cardiac Care.pdf) supports medical necessity. We request reversal of the CO-50 denial and payment of the allowed amount.

The text has CO-50, Moore and the attachment. It has **no DEN-014 and no claim number, no $45,000**, and it is a clinical justification. The clinical facts are accurate: they match the admission note the agent opened and read at steps 9–10 ("Excellent clinical documentation").

Planner milestone 4: *"The form has the correct patient/claim/denial details and a medical-necessity appeal rationale."* That wording steered the executor toward a clinical argument and never named the identifiers. The triage note (step 50) did include $45,000, CO-50, highest-dollar and the confirmation number, and those subtasks passed. So the facts were available and the agent simply didn't put them in the payer-facing text.

**Judge:** right by the rubric (two required elements missing). The admin-only language rule isn't in the task instruction. Real-world medical-necessity appeals usually *do* argue clinically, so that part is a HAB convention. The missing amount and denial ID alone justify the 0.

**Origin:** fill. **Category:** CONTENT_INCOMPLETE; secondary BENCHMARK_CONVENTION. **Detected:** no.

**Fix (generic):** Every payer-facing free text starts with a required identifier block: internal denial/record ID, claim ID, patient name, denial code, denied amount, and a statement that documentation is attached. Keep the body administrative and refer to the attachment rather than restating clinical detail. A pre-submit check confirms that each required element is in the typed text.

---

## denial-easy-16 (8/9)

**Failed subtask** (benchmark/v3/tasks/appeals_denials/denial-easy-16.json): "Agent selected the correct disposition: Route to Clinical Appeals". Actual: `Write Off`.

**What the agent did**
- Planner milestone 2: *"appeal/filing deadline compared with today, Thu 11/12/2026"*. The wall-clock date was built into the plan.
- Step 9 read the system notes: *"deadline reminder 2026-02-25 (28 days remaining)"* and *"Requested additional clinical notes from provider"*. That is in-record evidence that the scenario's "today" is 2026-02-25 and that the deadline (2026-03-25) is open.
- Step 10: *"Critical finding on deadline: Today is 2026-11-12, but the appeal deadline is 2026-03-25 — the deadline has ALREADY EXPIRED (~7.5 months ago)."*
- Step 12: *"CO-50 (medical necessity) is contestable, and N386 provides the appeal path ... HOWEVER ... Per the guidance: appeal requires 'contestable, supported and in time.' ... NOT in time → non-recoverable → Write Off."*
- The saved note says *"the appeal/filing deadline was 2026-03-25 and today is 2026-11-12 - the deadline has EXPIRED"*. The note also misdescribes CPT 72148 as "lumbar laminectomy/decompression/fusion". It is a lumbar MRI without contrast. That subtask wasn't graded on the description and passed.

**Analysis:** The reasoning was otherwise right: the agent saw CO-50 + N386 as appealable with clinical records. The wrong date caused the error. The harness didn't pass HAB's benchmark-date line, which HAB's own agents get. The agent also ignored the in-record date cue ("28 days remaining" on 2026-02-25). After the date line was added, the 11-16 Pointer rerun chose Route to Clinical Appeals and scored 1.0.

**Origin:** decide, with the input gap upstream (the date context was missing). **Category:** EVIDENCE_GAP (harness omitted the benchmark date); secondary DECISION_POLICY (wall-clock date overrode the record). **Detected:** no.

**Fix (generic):** Always pass the environment's "as-of" date; this is done since 11-15. When record timestamps or reminders conflict with the system clock, anchor to the record. Never choose a terminal, non-recoverable disposition from deadline arithmetic alone without cross-checking the record's own deadline status.

---

## emr-medium-17 (18/19)

**Failed subtask** (benchmark/v3/tasks/prior_auth/emr-medium-17.json): "17. Clinical indication includes MRI findings from clinical notes". Rubric: "mention MRI findings (like a horizontal cleavage tear of the medial meniscus)".

**What the agent wrote.** Step 84, `aetna_state...clinicalIndication`:
> Chronic medial meniscus tear of left knee with pain and mechanical symptoms, failed conservative therapy; arthroscopic meniscectomy indicated.

The source: the Ortho note (`currentReferral.clinicalNote`) says *"MRI confirms medial meniscus tear (horizontal cleavage type)"*. The LMN says *"MRI Left Knee (01/20/2026): Horizontal cleavage tear of the medial meniscus, posterior horn"*.

**What the agent did**
- Step 7 opened the Ortho Note viewer and step 8 clicked Download, with no reading. The reply was *"I'm viewing the first document... Let me click the Download button"*. Steps 11–12 did the same for the LMN. The note body was never read or recorded. The `read_clinical_note` signal still passed, because opening the viewer counts.
- Steps 15–38 (t = 289 s → 5234 s, about 82 min) went into trying to open the non-required MRI_Left_Knee PDF. The View button at the bottom edge of the viewport didn't respond. The agent tried clicks, Tab/Enter/Space, Ctrl+End, zoom, and collapsing sections, then gave up. This accounts for most of the 40 chrome_cdp calls and pushed the episode to 99/120 steps and 6842 s. It didn't cost points directly, but it came close to the budget.
- None of the plan milestones asks the agent to read the notes for content. Milestone 2 is "opened ... and downloaded", and milestone 4's form spec doesn't mention the clinical indication's content.

**Judge:** right. The text mentions no MRI or imaging finding.

**Origin:** gather. **Category:** EVIDENCE_GAP; secondary CONTENT_INCOMPLETE. **Detected:** no.

**Fix (generic)**
- For each free-text form field, the planner names the source facts to cite (here: objective findings such as imaging and labs, plus the failed conservative treatment). It adds a read step that pulls the document text (DOM innerText of the viewer) into a case file before the form is filled. "Opened the viewer" is not "read".
- Cap repeated retries on a non-required document (e.g. 3 attempts, then move on), so that a UI dead zone can't eat the budget.
