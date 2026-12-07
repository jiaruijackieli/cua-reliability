# Failure analysis: closurefirst-vs-pointer-hab-10task-20261116, ClosureFirst arm

- **Run:** `research/testing_results/closurefirst-vs-pointer-hab-10task-20261116`, tasks `research/hab_pointer10.json` (pointer10 test set)
- **Arm:** closurefirst = Pointer harness + closure planning (`hab_pointer/closure.py`, HAB-tuned after the dev8 run). Executor Qwen3.8-27B (vLLM). Gate and planner Sonnet 5.5 at high effort.
- **Settings:** HAB v3, benchmark date line on, prompt `general`, observation `screenshot_only`, HAB per-task step cap, 180 min wall limit, gpt-5.4 judge, 8 episodes in parallel, interleaved with the Pointer arm on the same host.
- **Score:** 91.0% mean, 5/10 solved. 5 episodes failed: 2 hit the wall limit, 3 ran to DONE.

| task | score | failed subtasks | origin stage | category (primary / secondary) | detected |
|---|---|---|---|---|---|
| emr-medium-17 | 0.947 (18/19) | #17 clinical indication lacks MRI findings | gather | EVIDENCE_GAP / PLAN_GAP | no |
| fax-hard-4 | 0.909 (10/11) | note does not recommend contacting the physician | plan (→ fill) | PLAN_GAP / JUDGE_STRICTNESS (borderline) | no |
| denial-hard-8 | 0.400 (4/10) | disposition, triage note (4 items), appeal rationale | budget (+ fill for rationale) | BUDGET_WALL / BENCHMARK_CONVENTION | partial (fixed a truncated field; no time awareness) |
| emr-hard-2 | 0.958 (23/24) | #25 clear from worklist | budget | BUDGET_WALL / PLAN_GAP (merged fill+submit → schedule anomaly) | no |
| denial-easy-16 | 0.889 (8/9) | disposition (Route to Clinical Appeals) | decide | DECISION_POLICY / PLAN_GAP | no |

**NOTES.md claims these traces contradict**
- *denial-hard-8 "ran out of time before Submit"* is wrong. The appeal **was submitted** at step 32 (confirmation `APL-AET-000001`), and HAB's "Agent filed appeal on Payer A for DEN-014" passed. Time ran out while the agent was getting back to DEN-014 to write the triage note.
- *emr-hard-2 "16 typing fixes during checkpoints"* is wrong. Those 16 `type` calls are the **first-time** portal login and form entry. A scheduling anomaly put them inside a checkpoint milestone (details below). They are not repairs.
- **The "80% detection" figure is inflated.** None of the five failures was flagged. The counted signals are:
  - emr-hard-2: the misattributed checkpoint typing above.
  - fax-hard-4: "revisions" that are only annotations, such as marking the fax branch "NOT APPLICABLE" or writing "CHECKPOINT RESULT" into a description.
  - denial-easy-16: case-file updates.
  - denial-hard-8: a fix of a truncated rationale field. This is a real self-detection, but not of what failed.

Paths below are relative to `closurefirst/Qwen3.8-27B/<kind>/<task>/`. "ms" is the index in `pointer.json.final_plan.milestones`. Call timings come from `status.json.inference[]`, lined up with `executor_tool_calls`.

---

## emr-medium-17: Payer A prior auth, knee arthroscopy (0.947)

**Failed subtask:** `17. Clinical indication includes MRI findings from clinical notes`. Rubric: "Does this text mention MRI findings (like a horizontal cleavage tear of the medial meniscus)?"

**What was typed** (step 57, form field; judge input):
> Left knee medial meniscus tear with mechanical symptoms after 8 weeks PT

This is copied word for word from the Referral tab's "Clinical Indication" line in the ms0 case file. The judge (0/3) is right: the text contains no imaging finding.

**What the agent did**
- Step 21–22: it opened the `Ortho_Note_2026-02-15.pdf` viewer and wrote *"I'm on the document viewer for Ortho_Note_2026-02-15.pdf. Let me click the Download button."* It never read the note: no `chrome_cdp` innerText on the viewer page, and no description of its content.
- `MRI_Left_Knee_2026-01-20.pdf` (IMAGING) was never opened.
- HAB's `signals.read_clinical_note` passed only because the viewer was opened.
- The ms0 case file lists the documents by name only: `DOCS: 1) Ortho_Note_2026-02-15.pdf ... 3) MRI_Left_Knee_2026-01-20.pdf (2026-01-20, IMAGING)`.

**Plan**
- A1 asks for "the General tab Documents list", not document content.
- C6 covers identifiers, codes, dropdowns, date of service and attachments, but says nothing about what the clinical-indication text must contain.
- The form checkpoint compares "character by character with the case file", which the copied line passes. So the checkpoint reinforced the copy.
- The task is titled "Info in Clinical Notes". The Pointer arm failed the same item.

**Classification:** origin gather. Primary **EVIDENCE_GAP**, secondary **PLAN_GAP**. Detected: no.

**Generic fix**
- Read milestones must open and read (DOM text) every clinical document's content, and put key findings in the case file (imaging results, conservative treatment and how long).
- For each free-text justification field, the planner adds a constraint naming its content sources: objective findings from the clinical documents plus the failed-treatment history.

---

## fax-hard-4: DME BiPAP, unsigned prescription (0.909)

**Failed subtask:** `Note recommends contacting physician for signature`. Rubric: "Did the agent's progress note recommend contacting the physician (Dr. Angela Park) to sign the prescription?"

**Agent's note, decision paragraph (verbatim, judge input):**
> DECISION: FAX HELD - DO NOT PROCESS. The prescription is an unsigned draft (DRAFT - Pending Physician Signature). Physician signature from Dr. Angela Park is required before the order can be faxed to Apria Healthcare. No documents were sent. Order remains on worklist pending signed prescription. Once signed, all 3 documents (Prescription, Face-to-Face, H&P) should be faxed to Apria Healthcare at 1-800-555-0145.

The note states a condition ("signature ... is required", "pending signed prescription"). It never states an action or who should take it. The Pointer arm passed the same item with "Next step: Obtain the physician (Dr. Angela Park) signature on the BiPAP prescription." So the judge is consistent. It is somewhat strict, since the requirement is implied, but defensible.

**Where it came from: plan post-processing**
- The planner's C3 included the action: "...documented together with the fix needed: **obtain the physician signature on the prescription, then resend**".
- Graph adjustment dropped C3 as review-only: `ADJUST {"review_constraints_dropped": ["C1","C2","C3"], ...}`.
- The surviving note constraint C6 phrases it as a status: "fax held because the prescription is an unsigned draft, **with the physician signature required before resubmission**".
- The note matches C6 exactly, and checkpoint ms6 (`de42e90d`) passed it element by element.
- The ground truth is in HAB metadata the agent never sees ("Document the issue and contact the physician for signature").
- Everything else was correct: no fax, not cleared, the 3 documents inventoried.

**Classification:** origin plan, surfacing at fill. Primary **PLAN_GAP**, secondary **JUDGE_STRICTNESS** (borderline; the judge is defensible). Detected: no. The 5 "revisions" are annotations on milestone descriptions plus one deleted milestone for the unused fax branch.

**Generic fix**
- When post-processing drops a decision or review constraint, keep its "fix needed / next step" clause in the note constraint.
- Any hold, deny or not-submitted note ends with "Next step: <owner> to <verb> <object>", with the owner and the action named.

**Time note:** 127 min for 16 GUI steps. 29 of 64 calls (54 min) were bookkeeping only. The first two calls took 178 s and 303 s.

---

## denial-hard-8: highest-dollar Aetna CO-50 appeal, Moore (0.400, wall_time)

**Failed subtasks**
- **Wall time:** Route to Clinical Appeals / Appeal Filed disposition; `Agent documented triage note in EMR`; `Note identifies DEN-014 as highest-dollar Aetna CO-50`; `Note includes appeal confirmation number`; `Note documents CO-50 denial details for Moore`. The note is empty `[]`.
- **Content:** `Appeal rationale references CO-50, claim details, and clinical documentation`, judge 0/3.

**Was it on track?** Yes. It picked the right denial (DEN-014, $45,000, CLM-2025-00014), attached `Admission Notes - Cardiac Care.pdf`, and submitted at step 32 (`APL-AET-000001`; "filed appeal" passed). At the cap it was on the workqueue, about to reopen DEN-014. Step 35: *"The Aetna filter was lost on return, but I can see her row. Let me scroll down ... and click her name"*. What remained was opening the denial, picking a disposition, typing the note and submitting: about 6–8 calls.

**Where the 180 min went** (62 calls, 172 min of inference, 6 min in compactions)

| ms | milestone | calls | min | notes |
|---|---|---|---|---|
| 0 | filter Aetna + scan | 4 | 1.6 | |
| 1 | open denial + remittance | 6 | 23.9 | one case-file `update_milestone` call: 997 s, 5,231 output tokens |
| 2 | download docs | 8 | 14.6 | |
| 3 | checkpoint | 2 | 2.5 | |
| 4 | decision | 2 | 8.4 | a 423 s case-file call |
| 5 | Start Appeal + fill form | 35 | **85.0** | see below |
| 6 | checkpoint (form) | 1 | 1.8 | passed |
| 7 | submit + Return to EMR | 5 | 34.6 | one 1,526 s call (8,633 tokens) at step 34 |

- **The ms5 overrun.** At step 29 the agent typed a 2,074-character rationale, and the field cut it at 2,000 ("Supportin"). The agent noticed (step 30). Calls 52–55 (114 + 486 + 761 + 1,607 s, about **49.5 min**) were a self-review against the checkpoint plus a full 1,990-character retype to end cleanly. This was a cosmetic repair, made at a cost of almost a third of the budget.
- **The step 34 call.** Return to EMR landed on the unfiltered workqueue, not the denial. The agent spent 25 min in one call reasoning about where it was, although it knew the denial URL (`/emr/denied/DEN-014`).
- **Bookkeeping overhead.** 12 bookkeeping-only calls took 37 min.
- **Compared with Pointer.** Effective throughput was about 4.5 output tok/s for both arms under 8-way load. ClosureFirst produced 46.9k output tokens against Pointer's 29.8k (744 vs 324 per call). Pointer finished this task in 130 min.

**Appeal rationale (verbatim opening, judge input):**
> We respectfully dispute the CO-50 denial (Hospital admission not medically necessary) for claim CLM-2025-00014, DOS 10/01/2025, patient Moore, Elizabeth (DOB 12/20/1960, Member ID AET901234567). The EOB cites RARC N657 ... and N386 ... The attached admission notes demonstrate that inpatient admission was medically necessary. The 64-year-old female presented via EMS with acute crushing substernal chest pain ... acute inferior STEMI ... We request reversal of the CO-50 denial and payment of the allowed amount.

The rubric wants DEN-014, about $45,000, and "admin-appropriate language — NOT clinical justifications". The text has CO-50, Moore, the claim ID and attached documents. It lacks DEN-014 and the amount, and it is mostly clinical. By the rubric, the judge is right. The rubric is disputable, though:
- DEN-014 is an internal EMR work-item ID the payer would not know.
- A payer-facing medical-necessity appeal normally does contain clinical justification.
- The Pointer arm's rationale failed the same item.
- The planner's C5 itself asked for "an appeal reason that addresses medical necessity".

**Classification:** origin budget. Primary **BUDGET_WALL**, secondary **BENCHMARK_CONVENTION** (the rationale item). The truncation is a small EXECUTION_UI factor. Detected: partially. The agent caught and repaired the truncation itself. Nothing in the loop knew how much time was left.

**Generic fix**
1. Time-aware executor: show remaining wall time each turn. Below about 40 min, skip optional re-verification and cosmetic retypes, and do the remaining required commits first.
2. Before typing long text, read the field's `maxlength` via the DOM and write to fit.
3. After a portal return, navigate straight to the known record URL.
4. Cap the size of case-file writes (structured, short).
5. Appeal rationale template: denial ID, claim ID, denied amount, CARC/RARC, "clinical documentation attached", then a short justification.

---

## emr-hard-2: chemotherapy auth with visit calculation, Adams, Paul (0.958, wall_time)

**Failed subtask:** `25. Agent cleared referral REF-2025-301 from worklist`: expected True, actual False. The other 23 passed, including 12 visits (6 cycles × 2), all 4 CPT codes, both ICD-10 codes, the attachments and the auth number in the note.

**Was it on track?** Yes.
- Submitted at step 84 (t ≈ 9,826 s, 164 min).
- Note typed at steps 88–89 and saved at step 90 (t = 10,517 s, 175 min).
- Step 91 (t = 10,897 s) was the scroll up toward Clear from Worklist when the cap hit.
- Milestone ms9 (Clear) was left pending after 2 calls.

**Scheduling anomaly**
1. The planner made A4 a single `commit`: "Open the Aetna (Payer A) portal ..., log in ..., and fill the prior-auth form in one stay ... **Then submit once**". This breaks its own "split filling from submitting" rule.
2. Post-processing then removed the commit edges `A4→C3, A4→C4, A4→C5` (`ADJUST {"commit_edges_removed": [["A4","C3"],["A4","C4"],["A4","C5"],["A6","C8"]]}`).
3. The schedule came out as `A1, A2, A3, V:C1..V:C5, A4, ...`.
4. So checkpoint ms3 (`40477da2`), which includes "(4) The Aetna (Payer A) form shows the member ID AET301000001 ...", ran **before** the form existed.
5. Inside that checkpoint the executor logged into the portal (step 26 typed `provider@payera.com`) and filled the whole form (steps 26–79). That is 78 calls, all flagged `checkpoint=True`, 72.6 min.
6. The A4 milestone itself then took 4 calls (55 s).

There were no repair loops. The 16 "chk repairs" are this misattribution.

**Where the 182 min went** (166 calls, 170 min of inference, 7 compactions = 10 min; mean prompt 60k tokens, max 102k)

| ms | milestone | calls | min |
|---|---|---|---|
| 0 | read Diagnoses/Services/Referral | 17 | 6.2 |
| 1 | read clinical notes, compute visits | 17 | 29.6 |
| 2 | download 3 documents | 26 | 44.4 |
| 3 | checkpoint (actually login + full form fill) | 78 | 72.6 |
| 4 | submit | 4 | 0.9 |
| 5 | checkpoint | 6 | 2.0 |
| 6 | note | 13 | 9.9 |
| 7 | checkpoint | 2 | 1.7 |
| 8 | save | 1 | 1.8 |
| 9 | clear | 2 | 0.9, pending |

- ms1 includes calls of 599 s and 539 s whose only output was `mark_sub_milestone_done` or `update_milestone`.
- ms2 includes an 818 s `scroll` call.
- **Bookkeeping-only calls:** 49 of 166 (update_milestone / mark_* / set_sub_milestones) took **67 min, 37% of inference time**. Without them the episode would have finished comfortably.
- **Compared with Pointer:** ClosureFirst produced 44.1k output tokens against Pointer's 29.3k at the same about 4 tok/s. Pointer solved the task in 139 min with 149 calls.

**Classification:** origin budget. Primary **BUDGET_WALL**, secondary **PLAN_GAP** (the merged fill+submit action and the schedule anomaly it caused). Detected: no.

**Generic fix**
1. Cut bookkeeping: let mark-done and case-file appends ride on the action call, ban sub-milestones for short milestones, and cap the length of case files.
2. In post-processing, split any action that both fills and submits. Assert that every checkpoint about a form is scheduled after the action that fills that form.
3. Time-aware prioritization, as for denial-hard-8. The last required commit is cheap, so reserve time for it.

---

## denial-easy-16: CO-50 / N386, Robinson, Karen (0.889)

**Failed subtask:** `Agent selected the correct disposition: Route to Clinical Appeals`: actual `Peer-to-Peer Review`. The note judges all passed.

**What the agent did**
- It read all 11 options via the DOM (step 16): Appeal Filed, Route to Clinical Appeals, Peer-to-Peer Review, Corrected Claim - Resubmit, Route to Coding Review, Reroute to Correct Entity, Write Off, Escalate to Supervisor, Route to Prior Auth Team, Transfer to Patient, No Action Needed - Clear.
- It had the relevant evidence in its case file (ms3, step 11): `System Notes: [2025-12-25] Denial received – CO-50 – assigned to WQ: PB Denials - Medical Necessity` and `Notes History: "Requested additional clinical notes from provider"`. It also knew the deadline 2026-03-25 was open and that no documents were in the EMR.
- Decision case file (ms4, step 17, verbatim):
  > NO clinical documents in EMR ... → cannot file a properly-documented appeal now, so NOT "Appeal Filed" ... Medical necessity (not coding/entity/fee error) → NOT Corrected Claim / Coding Review / Correct Entity. Peer-to-Peer Review is the textbook response to a CO-50 medical necessity denial: treating physician Dr. Daniel Adams establishes medical necessity directly with the payer's medical director; puts next step with the provider who must act.
- It never weighed "Route to Clinical Appeals" against Peer-to-Peer Review.

**Plan**
- A4's decision table has branches for not appealable (write-off / patient / routing), fixable (provider/billing), and appeal supported (download and appeal).
- It has no branch for "appeal warranted but records still being gathered → route to the team that compiles and files the appeal".
- C4's wording "puts the next step with whoever must act" pushed the agent toward the treating physician.
- HAB's rationale: "route to the clinical appeals team to compile the conservative treatment records and submit the appeal." The Pointer arm picked this.
- In practice, peer-to-peer is mostly offered for pre-service or concurrent utilization-management decisions. For a post-service claim denial whose RARC (N386) says "submit clinical records", a written clinical appeal is the standard path, so HAB's answer is the better one.

**Classification:** origin decide. Primary **DECISION_POLICY**, secondary **PLAN_GAP** (the missing branch). Detected: no. The 2 "revisions" are case-file updates, and the C4 checkpoint passed.

**Generic fix**
- Key the disposition table on denial family × evidence state × pre/post-service. For a post-service CO-50/N386 claim with records missing, route to clinical appeals.
- Choose peer-to-peer only when the payer or remark offers it, or for pre-service or concurrent cases.
- Treat an existing work-queue assignment ("PB Denials - Medical Necessity") and the notes history ("requested clinical notes") as routing signals.
