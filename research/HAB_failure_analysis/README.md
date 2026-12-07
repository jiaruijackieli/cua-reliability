# HAB failure analysis: every failed episode across all HealthAdminBench runs (as of 2026-11-16)

Scope: all 8 HAB result sets in `research/testing_results/`. That is 92 episodes; 38 were not fully solved, with 73
failed subtasks between them. I traced every failed episode to the step where it went wrong, using traj/turns,
work orders, audits, the graded `final_state`, the HAB task JSON and the portal source.

| file | what it holds |
|---|---|
| `README.md` | this page: cross-run taxonomy, recurring patterns, harness bugs, benchmark issues, fix list |
| `episodes.csv` | one row per failed episode: origin stage, primary/secondary cause, self-detected, cause, fix status |
| `failed_subtasks.csv` | all 73 failed HAB subtasks (expected vs actual, judge votes); regenerate with `extract_failures.py` |
| `run_summary.csv` | per-run totals |
| `runs/*.md` | per-run, per-episode evidence: quoted agent text, step numbers, file paths, a fix for each |

Only the eval files of the failed tasks themselves were read. All of them are pointer10 or dev30 tasks, and no
test105 eval file was opened.

## 1. Runs covered

| run | arm (models) | tasks | solved | subtask % | failed episodes | failed subtasks |
|---|---|---|---|---|---|---|
| pointer-hab-10task-20261111 | pointer (Sonnet 5.5 planner + Qwen3.8-27B, screenshot) | 10 | 4 | 91.0 | 6 | 12 |
| casefile-hab-10task-20261115 | casefile v1 (Opus 5.5 all roles, `both`) | 10 | 9 | 99.0 | 1 | 1 |
| casefile-hab-dev20-20261115 | casefile v1 | 20 | 9 | 85.8 | 11 | 29 |
| casefile-hab-dev20-v2-20261115 | casefile v2 | 20 | 12 | 92.0 | 8 | 11 |
| casefile-hab-v3check-20261115 | casefile v3 | 4 | 3 | 98.5 | 1 | 1 |
| closurefirst-hab-dev8-20261115 | closurefirst (Sonnet 5.5 + Qwen3.8-27B, screenshot) | 8 | 5 | 95.5 | 3 | 5 |
| closurefirst-vs-pointer-…-20261116 | closurefirst | 10 | 5 | 91.0 | 5 | 10 |
| closurefirst-vs-pointer-…-20261116 | pointer (rerun with the date line) | 10 | 7 | 96.3 | 3 | 4 |

Failed episodes by task family: appeals/denials 19, prior auth 17, DME 2. The appeals/denials episodes account for
43 of the 73 failed subtasks.

## 2. Where tasks fail: origin stage × root cause (38 episodes)

Each episode is assigned the stage where the error first entered:
- **plan / gather / perceive / carry:** information. The plan missed something, or a fact was never read, was
  misread, or was lost after reading.
- **decide:** a wrong judgment, or a wrong work order.
- **fill:** a form or text was incomplete.
- **audit:** a check blocked a correct commit.
- **budget:** the agent ran out of steps or time.

| primary cause | n | Pointer (9) | ClosureFirst (8) | casefile (21) | typical example |
|---|---|---|---|---|---|
| DECISION_POLICY: wrong disposition or routing | 11 | 2 | 2 | 7 | Write Off for a fixable CO-4/MA130 coding error; Peer-to-Peer instead of Clinical Appeals |
| EVIDENCE_GAP: needed fact never read | 6 | 4 | 1 | 1 | ortho note "downloaded" but never read, so no MRI findings |
| CONTENT_INCOMPLETE: note or letter missing a required element | 6 | 3 | 0 | 3 | appeal letter without denial ID DEN-014 or the $45,000 amount |
| BENCHMARK_CONVENTION: HAB's answer is disputable | 5 | 0 | 0 | 5 | emr-medium-18 "Inpatient Surgical" with nothing in the record saying inpatient |
| FORM_OPTION: wrong dropdown or category | 4 | 0 | 0 | 4 | note saved as "Administrative", so HAB ignores it and Clear stays disabled |
| PLAN_GAP: planner dropped or misstated a requirement | 2 | 0 | 2 | 0 | graph post-processing dropped the "obtain physician signature" next step |
| BUDGET_WALL: 180-min wall limit | 2 | 0 | 2 | 0 | denial-hard-8 / emr-hard-2: on track, out of time |
| FACT_LOSS: read correctly, then lost | 1 | 0 | 1 | 0 | DOS 2026-06-21 seen at step 5, today's date typed at step 42 |
| OVER_BLOCKING: audit refused a correct commit | 1 | 0 | 0 | 1 | denial-medium-2: appeal blocked over the payer's own seed-data mismatch |

Origin stage, all 38: decide 23, gather 5, fill 4, plan 2, budget 2, carry 1, audit 1.
PERCEPTION, BUDGET_STEPS and EXECUTION_UI show up only as secondary causes: J06.9 read as "306.9", the 20-step cap
on easy tasks, and a CPT code typed without clicking Add.

**The failure profile follows the model, not only the architecture.**
- **Arms with the 27B executor (Pointer, ClosureFirst)** fail at the information stages: gather, carry and fill.
  They open documents without reading them, drop facts between screens, and type text the planner wrote instead of
  text from the record.
- **casefile (Opus everywhere)** has almost no information failures, apart from a harness capture bug. 18 of its 21
  failures enter at decide: the work order is executed faithfully, but it is wrong.
- **So swapping the casefile operator to 27B (the next planned run)** should be expected to reintroduce the
  gather/carry class.

## 3. Recurring patterns (generic, cross-task)

### P1. Denial disposition policy: 11 primary, plus several secondary; the largest single class
- **Remedies were treated as sharing one window** (denial-easy-4, Pointer, both runs). A lapsed appeal deadline was
  read as "no recourse", giving Write Off, even though the MA130 remark names a corrected claim, which falls under
  timely filing. In the 11-16 rerun the planner even pre-picked Write Off at plan time.
- **A status option was selected for an action never taken.** "Appeal Filed" was chosen with no appeal filed
  (ClosureFirst denial-easy-8, casefile denial-hard-13). In real use this is a false record entry.
- **Routing:**
  - CO-50/N386 post-service, records pending, already in the Med-Necessity WQ: the agent chose Peer-to-Peer instead
    of Route to Clinical Appeals (ClosureFirst denial-easy-16).
  - CO-197: the agent appealed instead of handing off to the prior-auth team for retro-auth (casefile v1
    denial-hard-6).
  - Expired deadline plus an unclear path: the agent did not escalate (casefile v1 denial-easy-7).
- **Patient responsibility** (denial-easy-17 ×2). The playbook let a PR group code stand in for consent, so the note
  never says to verify the financial-responsibility form before billing.
- **Fix direction.** A disposition table keyed on CARC group/family × evidence state × pre/post-service, with
  separate remedy windows. List every option before choosing. Status options only after the action has been
  observed. The planner states criteria rather than choosing the option.

### P2. Written fields omit what the rubric checks: 6 primary, and present in about 12 episodes
- **denial-hard-8 has failed "Appeal rationale references CO-50, claim details…" in every run of it: 4/4, across
  all three architectures.** The letters omit DEN-014 and the $45,000 amount, and argue clinically. The judge's
  "administrative language" expectation is not in the instruction, which is why it is also marked
  BENCHMARK_CONVENTION.
- **Other omissions:**
  - the patient name (fax-hard-4, Pointer);
  - the "next step: obtain the signature" (fax-hard-4, ClosureFirst);
  - the expired authorization's dates (emr-easy-20);
  - the J06.9 code (denial-easy-4 ×2);
  - the hold-until-retro-auth sequencing (denial-hard-6 ×3);
  - the form check (denial-easy-17 ×2).
- **Fix direction.** A fixed header in every note or letter: patient, MRN/DOB, internal record ID, claim, codes and
  amount. Then "Next step: owner + action", and explicit gates for dependent items ("hold X until Y is approved").
  Before submitting, check each of these elements.

### P3. "Opened" is treated as "read": 6 episodes, all on the 27B executor
- **emr-medium-17 failed in all 3 executor-arm runs.** The ortho note was opened or downloaded but never read, so the
  clinical indication had no MRI findings. In the 11-16 Pointer run the planner wrote the indication text itself
  and the executor typed it.
- **emr-hard-2 (11-12).** The agent opened the Dx/Services tabs without recording the codes, and typed a CPT code
  without clicking Add.
- **denial-hard-8 (Pointer 11-16).** The document was viewed, downloaded and closed without being read. The letter
  then **fabricated** the clinical facts: "cardiogenic shock" where the record says STEMI I21.09, a made-up
  facility, and made-up line amounts.
- **HAB credits this behaviour.** Its "agent read the note" checks pass on open, which hides this class behind a
  passing subtask.
- **Fix direction.**
  - Extract the text of every document and tab into a case file.
  - Each free-text field names its source facts.
  - A list item counts only once it appears in the form's added rows.
  - Every factual claim in payer-facing text must trace to something read; otherwise refer to the attachment.

### P4. Options and defaults the agent never saw or silently changed: 4 primary, 7 episodes in total
- **Note category (emr-easy-2 ×2, emr-hard-10 ×2).** The work order asked for an "insurance/eligibility" note
  category, so the operator switched the default "Authorization Determination" to "Administrative". The portal
  counts only the authorization category (`emr/referral/[id]/page.tsx`), and Clear from Worklist stays disabled
  without such a note. Fixed in v3.
- **Payer form case type and request type (emr-medium-16 ×3, emr-medium-18 ×3).** The read-only harvest guard
  blocks the "Submit Authorizations" link, so the payer form's options are never captured before Decide. The work
  order therefore has no field for them, and the operator improvises.
- **Fix direction.** Allow navigation-only links in harvest and capture the option lists of every form. Never change
  a default the work order does not mention. When a button stays disabled, check the defaults that were changed.

### P5. Budget: 2 primary (wall time), 2 secondary (step cap)
- **ClosureFirst loses on time, not correctness** (denial-hard-8 0.40, emr-hard-2 0.958, test run).
  - 49 of 166 calls in emr-hard-2 did only milestone bookkeeping: 67 minutes, 37% of inference time.
  - The executor produced 44–47k output tokens, against Pointer's 29–30k.
  - denial-hard-8 spent about 50 minutes retyping a rationale that the field had cut at 2,000 characters.
- **Casefile v1 hit the 20-step cap on easy tasks** (emr-easy-2, emr-easy-20). The v2 step budget mostly fixed this.
- **Fix direction.** Fold bookkeeping into the action calls, read a field's maxlength before typing, show the
  remaining time and skip cosmetic repairs when it runs low, and reserve budget for the final commit.

### P6. Verification almost never catches the failure
- **Detection is low everywhere.** 33/38 failed episodes were not flagged at all, 3 were partly flagged, and 2 were
  flagged. One of those 2 is denial-medium-2, where the flag *was* the error (an over-block).
- **The audits check the wrong thing.** casefile's final audit checks execution against the work order, so it
  cannot see a wrong decision: it passed 8/11 dev20 v1 failures. Pointer ends every episode with DONE.
- **ClosureFirst's reported 80% detection is inflated.** It counts case-file updates, annotations, and first-time
  form entry done inside a checkpoint. The only real self-detection was the truncated rationale in denial-hard-8,
  and that is not what failed.
- **Fix direction.** An independent decision check: re-derive the disposition from the evidence and compare. Add an
  element checklist for written fields (P2) and a read-back of list counts against the source.

## 4. Harness bugs found (behind several failures)
1. **No benchmark-date line in the 11-12 Pointer port.** This *did* cause denial-easy-16 (11-12): the real date was
   used, so the deadline was judged expired and the agent chose Write Off. The rerun with the date line solved the
   task. It did *not* cause denial-easy-4, as the earlier memory note already says. Fixed 11-15.
2. **casefile harvest captures once per batch.** When several tab clicks are batched, the intermediate pages are lost
   (emr-easy-2 v2, emr-easy-20 v2: the auth valid-dates tab never reached Decide). Open.
3. **The casefile read-only guard blocks the navigation link to the payer request form,** so option capture never
   reaches it (emr-medium-16/18). Open.
4. **ClosureFirst merges fill and submit.** The planner put fill and submit into one action (A4), and post-processing
   removed the A4→checkpoint edges, so the form checkpoint ran before the form existed (emr-hard-2). Graph
   post-processing also drops constraints together with their next-step clause (fax-hard-4). Open.
5. **The casefile auditor takes values from the operator's log rather than the page** (denial-medium-2). It also has
   no fallback-note path after a block: two repair rounds took no action. The v2 fix/discrepancy/blocking change
   addresses the block. Whether a fallback note is now written is untested.

## 5. Benchmark-side issues (count these separately from agent error)

| task | issue | episodes affected |
|---|---|---|
| emr-medium-18 | Expects "Inpatient Surgical". The patient data has no admission, length-of-stay or facility field, "To Be Admitted"/"Elective" appear on all 48 worklist rows, and "inpatient" appears only in the task title. The agent picked Outpatient deliberately after seeing the options. | casefile v1/v2/v3 |
| denial-easy-8 | Expects Transfer to Patient for CO-96. The record has no waiver/ABN, the 835 shows group CO with $0 patient responsibility, and HAB's own rationale says "assuming proper financial consent/ABN was obtained". (ClosureFirst's "Appeal Filed" answer is wrong under any convention.) | casefile v1/v2; partly ClosureFirst dev8 |
| denial-medium-2 | Payer A's hard-coded record for CLM-2025-00024 has a DOB (1982-08-09), provider (Dr. Lisa Wang) and deadline that disagree with the EMR (`payer-a/appeals/page.tsx`). This is a seed-data inconsistency that a careful auditor treats as a reason to stop. | casefile v1 |
| denial-hard-8 | The rubric wants an administrative rationale with no clinical justification. The instruction doesn't say so, and a clinical argument is normal for a CO-50 appeal. The missing DEN-014 and $ amount are fair misses. | all 4 runs |
| any "read the note" check | Passes on opening the viewer, so it does not measure reading (P3). | hides failures; no score effect |

The judge (gpt-5.4, 3 votes) was right on every failed LLM-judge item the agents reviewed, given the agent's final
text. Borderline cases: the modifier item in denial-easy-4 (11-12), the next-step wording in fax-hard-4
(ClosureFirst), and the sequencing item in denial-hard-6.

## 6. Status of every failure class (what is fixed, what is still open)

| class | fixed by | evidence it worked | still open |
|---|---|---|---|
| Date line missing | 11-15 port fix | denial-easy-16 solved in the 11-16 Pointer run | none |
| Note category | casefile v3 rule | emr-easy-2 and emr-hard-10 solved in v3check | none for casefile; not in Pointer or ClosureFirst prompts |
| Surgical case type | casefile v3 CPT-section rule | emr-medium-16 solved in v3check (24/24) | the harvest guard still hides the payer-form options |
| Disposition table (casefile) | v2 playbook | denial-easy-7, denial-hard-13 and denial-medium-2 gained in v2 | denial-easy-17 (PR group ≠ consent), denial-hard-6 sequencing; none of it is in the Pointer or ClosureFirst prompts |
| Record IDs in written fields | casefile post-10task rule | not re-run on denial-hard-8 | denial-hard-8 has never passed in any arm |
| Over-blocking | v2 fix/discrepancy/blocking | denial-medium-2 solved in v2 | no fallback-note path |
| Opened ≠ read, fabrication | none | none | all executor-arm runs |
| ClosureFirst wall time | none | none | bookkeeping calls, maxlength retyping, fill/submit merge |
| Batched-harvest capture | none | none | emr-easy-20, emr-easy-2 coverage wording |

**Estimated casefile dev30 ceiling (not a measured run).** This takes v1 pointer10, v2 dev20 and the three tasks
fixed in v3check, which comes to about 24/30.
- 6 failures remain: emr-medium-18, denial-easy-8, emr-easy-20, denial-easy-17, denial-hard-6 and denial-hard-8.
- 2 are benchmark convention: emr-medium-18 and denial-easy-8.
- 4 are fixable: the P2 note elements and the harvest-capture bug.

## 7. Corrections to earlier write-ups (found during this analysis)
- **closurefirst-vs-pointer…/NOTES.md:**
  - denial-hard-8 *did* submit the appeal (step 32, APL-AET-000001). Time ran out going back to write the triage
    note, not before Submit.
  - emr-hard-2's "16 typing fixes during checkpoints" was first-time form entry inside a checkpoint that was
    scheduled too early.
  - The 80% detection figure is inflated (P6).
- **casefile-hab-dev20-v2…/NOTES.md:**
  - emr-medium-18 is a retinal detachment repair (CPT 67108), not an epidural injection, and the v3 surgical rule
    does not fix it.
  - emr-easy-20's note did name the expired authorization; what it lacked was the expiry date.
- **casefile-hab-dev20…/NOTES.md:** the denial-medium-2 open question is resolved. The operator opened the right
  claim, and the auditor was too strict about read-only payer seed data.
- **pointer-hab-10task-20261111/NOTES.md:** that run does have traj.jsonl with each step's reply; only the page-JS
  code is missing.
- **Caveat on casefile v1:** `hab_casefile/prompts.py` on disk is the v2/v3 playbook, and the v1 text is not
  archived. Statements about v1 rules come from the work orders quoting it.
