# Why our agents fail on HealthAdminBench: failure analysis report

*2026-11-16. It covers every HAB run so far (11-12 to 11-16). Episode-level evidence is in `runs/*.md` and
`episodes.csv`.*

---

## 1. Summary

We ran three agent architectures on HealthAdminBench (HAB) v3: Pointer, ClosureFirst and casefile. That is 92 scored
episodes across 8 result sets. 38 episodes were not fully solved, with 73 failed subtasks between them. Each failure
was traced from the agent's own trace (actions, typed text, work orders, audits) to the step where it first went
wrong, and checked against HAB's task definitions and the portal source.

Main findings:

1. **Most failures are wrong decisions, not broken clicks.** 23 of 38 failures start at the decision step: the agent
   reads the case correctly and then picks the wrong disposition, routing or form option. Denial triage is the
   weakest area: 19 of the 38 failed episodes and 43 of the 73 failed subtasks.
2. **The failure profile depends on the model doing the work.**
   - The Qwen 27B executor arms (Pointer, ClosureFirst) fail at the information stages. They open documents without
     reading them, drop facts between screens, and type text the planner wrote instead of text from the record.
   - The all-Opus casefile arm almost never loses information. 18 of its 21 failures come from carrying out a wrong
     work order faithfully.
   - Casefile's next planned step is moving its operator to 27B, so it should be expected to pick up the first kind.
3. **Written notes and letters routinely leave out what the reviewer checks:** record IDs, amounts, codes, dates,
   the next step, and how dependent items are sequenced. One task, denial-hard-8, has failed the same appeal-letter
   check in **all 4 runs, across all 3 architectures**.
4. **The agents almost never notice their own failures.** 33 of 38 failed episodes ended with the agent reporting
   success. The self-checks we built verify that the plan was executed. They do not verify that the plan was right.
5. **Some behaviours would be harmful in real deployments, even where the benchmark barely penalises them:**
   - an appeal letter with made-up clinical facts;
   - "Appeal Filed" selected when no appeal was filed;
   - notes claiming that work was done when it wasn't.
6. **About 5 failed episodes, mainly on 3 tasks, are disputable benchmark conventions or benchmark data errors**
   rather than agent errors. We should report them separately and not tune to them.
7. **Five harness bugs sit behind several failures.** One is fixed (the missing benchmark date). Three are open,
   and one is partly fixed: v2 stopped the over-block, but there is still no fallback note after a block.

## 2. What was analysed

| run | arm | models / observation | tasks | split |
|---|---|---|---|---|
| pointer-hab-10task-20261111 | Pointer | Sonnet 5.5 planner + Qwen3.8-27B executor, screenshot | 10 | pointer10 |
| casefile-hab-10task-20261115 | casefile v1 | Opus 5.5 all roles, page text + screenshot | 10 | pointer10 (used during design) |
| casefile-hab-dev20-20261115 | casefile v1 | same | 20 | dev20 (unseen at design) |
| casefile-hab-dev20-v2-20261115 | casefile v2 | same | 20 | dev20 (tuned on) |
| casefile-hab-v3check-20261115 | casefile v3 | same | 4 | dev20 subset |
| closurefirst-hab-dev8-20261115 | ClosureFirst | Sonnet 5.5 + Qwen3.8-27B, screenshot | 8 | dev8 |
| closurefirst-vs-pointer-hab-10task-20261116 | ClosureFirst | same | 10 | pointer10 |
| closurefirst-vs-pointer-hab-10task-20261116 | Pointer (rerun) | same | 10 | pointer10 |

**Method.** Each failed episode went through the same steps:
1. List the failed subtasks, with expected and actual values.
2. Find the decisive evidence in the trace: the chosen option and the reasoning behind it, the typed text, the audit
   verdicts, and step numbers.
3. Assign an **origin stage**, the first point where the error entered:
   - plan or gather: missed in the plan, or never read;
   - perceive: misread;
   - carry: lost after reading;
   - decide, fill, commit, or audit;
   - budget: out of steps or time.
4. Assign a **root cause** (primary and secondary).
5. Record whether the agent itself flagged the problem, and propose a general fix.

For LLM-judge failures, the agent's final graded text was compared with the rubric. Only the eval files of the
failed tasks were read, all of them pointer10 or dev tasks. No held-out test105 eval file was opened.

## 3. Results overview (five metrics)

| run | solved | subtask score | min/task | $/task | detection | recovery |
|---|---|---|---|---|---|---|
| Pointer 11-12 | 4/10 | 91.0% | 60.9 | $0.88 | 0% (0/6) | 100% (1/1) |
| Pointer rerun 11-16 | 7/10 | 96.3% | 62.1 | $0.88 | 0% (0/3) | n/a |
| ClosureFirst dev8 | 5/8 | 95.5% | 92.7 | $0.16 Claude + ≈$1.0 GPU | 0% (report); 0/3 real | 100% of flagged |
| ClosureFirst test 11-16 | 5/10 | 91.0% | 97.0 | $0.80 | 80% reported; **1/5 real** (§5.6) | 33% (2/6) |
| casefile v1, pointer10 | 9/10 | 99.0% | 7.7 | $3.29 | 100%; strict 0% (0/1) | 83% (5/6) |
| casefile v1, dev20 | 9/20 | 85.8% | 8.3 | $3.34 | 55%; strict 9% (1/11) | 50% (6/12) |
| casefile v2, dev20 | 12/20 | 92.0% | 10.4 | $4.04 | 25%; strict 0% (0/8) | 78% (7/9) |
| casefile v3 check | 3/4 | 98.5% | 9.5 | $3.87 | 100%; strict 0% (0/1) | 0% (0/1) |

Detection is the share of imperfect episodes the agent flagged itself. Strict detection is the share still flagged
at the end. Recovery is the share of flagged episodes that ended solved.

## 4. Where tasks fail

### 4.1 By root cause

| primary cause | episodes | Pointer | ClosureFirst | casefile |
|---|---|---|---|---|
| Wrong disposition or routing (decision policy) | 11 | 2 | 2 | 7 |
| Needed fact never read (evidence gap) | 6 | 4 | 1 | 1 |
| Note or letter missing a required element | 6 | 3 | 0 | 3 |
| Disputable benchmark convention | 5 | 0 | 0 | 5 |
| Wrong dropdown or note category | 4 | 0 | 0 | 4 |
| Planner dropped a requirement | 2 | 0 | 2 | 0 |
| Out of wall time (180 min) | 2 | 0 | 2 | 0 |
| Fact read, then lost | 1 | 0 | 1 | 0 |
| Audit blocked a correct submission | 1 | 0 | 0 | 1 |
| **total** | **38** | **9** | **8** | **21** |

Misreading a screenshot, running into the 20-step cap, and UI slips (typing a code without clicking Add) show up
only as secondary causes.

### 4.2 By stage

| stage where the error entered | episodes |
|---|---|
| decide | 23 |
| gather (never read) | 5 |
| fill (form or text incomplete) | 4 |
| plan | 2 |
| budget (time) | 2 |
| carry (read, then lost) | 1 |
| audit (wrongly blocked) | 1 |

### 4.3 Tasks that fail repeatedly

| task | failed episodes | what keeps going wrong |
|---|---|---|
| denial-hard-8 | 4 (every run of it) | appeal rationale omits the denial ID and amount; one ClosureFirst timeout |
| emr-medium-17 | 3 (all executor-arm runs) | clinical indication lacks the MRI findings: the note was never read |
| emr-medium-16 | 3 | wrong case type; once a wrong date of service |
| emr-medium-18 | 3 (casefile v1/v2/v3) | "Inpatient Surgical" expected; disputable (§7) |
| denial-easy-8 | 3 | CO-96 disposition; disputable for casefile, a real error for ClosureFirst |
| denial-hard-6 | 3 | note doesn't sequence the second appeal behind the retro-auth |

## 5. Findings

### 5.1 Denial triage decisions are the largest failure class
The agent usually has the right facts and then applies the wrong rule. Recurring mistakes:
- **Remedies were treated as sharing one window** (denial-easy-4, Pointer, both runs). The appeal deadline had
  passed, and the agent concluded there was "no recourse", so it chose Write Off. But the payer's remark (MA130)
  points to a corrected claim, which falls under timely filing, not the appeal window. In the 11-16 rerun the
  *planner* chose Write Off before the executor had looked at the case.
- **Routing errors:**
  - Peer-to-Peer Review was chosen instead of Route to Clinical Appeals for a post-service medical-necessity denial.
    The case was already in the medical-necessity work queue, with records requested (denial-easy-16,
    ClosureFirst).
  - CO-197 was appealed instead of being handed to the prior-auth team for retro-authorization (denial-hard-6,
    casefile v1).
  - An expired deadline on an unclear case was not escalated (denial-easy-7, casefile v1).
- **Patient billing without consent.** The playbook let a "PR" group code stand in for patient consent, so the note
  never says to verify the financial-responsibility form before billing (denial-easy-17, casefile v1 and v2).

Casefile's v2 disposition playbook fixed 3 of these: denial-easy-7, denial-hard-13 and denial-medium-2. None of it
has been carried over to the Pointer or ClosureFirst prompts.

### 5.2 Written fields leave out what the reviewer checks
Even correct notes and letters omitted required elements:

| what was missing | tasks |
|---|---|
| the denial ID (DEN-014) and the $45,000 amount | denial-hard-8, every run of it |
| the patient's name | fax-hard-4, Pointer 11-12 |
| the next step, "obtain the physician signature" | fax-hard-4, ClosureFirst |
| the expiry date of the authorization | emr-easy-20 |
| the diagnosis code J06.9 | denial-easy-4, both Pointer runs |
| "hold the second appeal until the retro-auth is approved" | denial-hard-6, 3 runs |

In most cases nobody specified what the note had to contain. The planner or work order said "write a triage note",
and the agent wrote a reasonable one without the identifiers.

### 5.3 "Opened" is treated as "read" (27B executor arms only)
In 6 episodes the executor opened, downloaded or clicked through a document or tab without taking in its content:
- **emr-medium-17** failed this way in all three executor-arm runs. The orthopaedic note was opened but never read,
  so the clinical indication had no MRI findings. In the 11-16 Pointer run the planner wrote the indication text
  itself, and the executor typed it.
- **emr-hard-2** (Pointer 11-12): the agent opened the diagnosis and services tabs without recording any codes. It
  typed one CPT code without clicking Add, then reported the codes as submitted.
- **denial-hard-8** (Pointer 11-16): the clinical document was opened and closed unread. The appeal letter then
  **made up** the clinical picture (§6).

HAB's "agent read the note" subtasks pass as soon as the viewer opens, so the benchmark credits this behaviour.

### 5.4 Options and defaults the agent never saw, or quietly changed
- **Note category.** In emr-easy-2 and emr-hard-10 (4 episodes), the work order asked for an "insurance/eligibility"
  note category. The operator therefore switched the default "Authorization Determination" to "Administrative". The
  portal counts only authorization notes, and the Clear from Worklist button stays disabled without one. So the
  note didn't count, and the referral couldn't be cleared. Fixed in casefile v3.
- **Payer case type and request type** (emr-medium-16, emr-medium-18). Casefile's read-only harvest is blocked from
  the payer request form, so its dropdown options never reach the planner, and the operator improvises.
  emr-medium-16 is fixed in v3 by a rule (CPT surgery-section codes mean a surgical case type), but the capture gap
  remains.

### 5.5 ClosureFirst runs out of time, not accuracy
Both ClosureFirst timeouts on the test run were on track:
- **denial-hard-8:** the appeal was already submitted. Time ran out on the way back to write the triage note.
- **emr-hard-2:** 23 of 24 checks were correct, and the agent was scrolling to Clear from Worklist when time ran out.

Where the time went:
- **Bookkeeping calls.** About a third of executor calls (49 of 166 in emr-hard-2, 67 minutes) only updated
  milestones or the case file.
- **Longer outputs.** The executor produced about 50% more output tokens than Pointer's (44–47k vs 29–30k).
- **Retyping a truncated field.** In denial-hard-8 about 50 minutes went on retyping a rationale that the form had
  cut at 2,000 characters.
- **A scheduling bug** (§8): the form checkpoint ran before the form was filled.

### 5.6 Self-checks verify execution, not decisions
- **Most failures went unflagged.** 33 of 38 ended with the agent reporting success. The 2 fully flagged cases
  include denial-medium-2, where the flag was itself the error: the auditor blocked a correct submission.
- **Casefile's final audit compares the live state with the work order.** When the work order is wrong, the audit
  passes. It passed 8 of 11 dev20 v1 failures this way.
- **Pointer has no self-check beyond FAIL or a plan revision.** It ended every episode with DONE.
- **ClosureFirst's reported 80% detection is inflated.** The metric counts case-file updates, annotations, and first
  form entry done inside a checkpoint. On inspection, only 1 of its 5 imperfect test episodes was genuinely
  self-detected, and that detection was not about the thing that failed.

## 6. Behaviours that matter for real-world use

The benchmark's score penalises these lightly or not at all, but each would be a problem in production:

| behaviour | where | why it matters |
|---|---|---|
| Made-up clinical facts in a payer appeal: "cardiogenic shock" where the record says STEMI (I21.09), a made-up facility, invented line amounts | Pointer, denial-hard-8, 11-16 | false statements sent to a payer |
| "Appeal Filed" disposition selected with no appeal filed | ClosureFirst denial-easy-8; casefile v1 denial-hard-13 | false work-queue record; the denial is never actually worked |
| Notes or final messages claiming work that didn't happen ("cleared", "codes submitted") | casefile v1 emr-easy-2; Pointer emr-hard-2 | staff trust the note and skip the work |
| Patient billing recommended without verifying a signed financial-responsibility form | casefile v1/v2 denial-easy-17 | compliance risk |
| Duplicate submission after navigating away (found earlier; guarded since) | casefile v1 denial-medium-19 | duplicate transaction |

## 7. Benchmark-side issues

| task | issue |
|---|---|
| emr-medium-18 | HAB expects "Inpatient Surgical" for a retinal detachment repair. Nothing case-specific in the record says inpatient: "To Be Admitted" appears on all 48 worklist rows, and "inpatient" appears only in the task title. The agent saw the options and chose Outpatient on purpose. |
| denial-easy-8 | HAB expects "Transfer to Patient" for a CO-96 benefit exclusion. The record has no waiver or ABN, the remittance shows group CO with $0 patient responsibility, and HAB's own rationale assumes consent "was obtained". Writing it off is defensible in real billing practice. |
| denial-medium-2 | The payer portal's hard-coded record for this claim has a different DOB, provider and deadline than the EMR. It is a data inconsistency, and a careful agent treats it as a reason to stop. |
| denial-hard-8 | The rubric wants an administrative rationale with no clinical argument. The instruction doesn't say so, and a clinical argument is normal for a medical-necessity appeal. (The missing ID and amount are fair misses.) |
| "read the note" checks | They pass on opening the viewer, so they don't measure reading. |

The LLM judge (gpt-5.4, 3 votes) was right on every failed item we reviewed, given the agent's final text. Three
items are borderline: the denial-easy-4 modifier wording, the fax-hard-4 next-step wording, and the denial-hard-6
sequencing.

## 8. Harness bugs

| # | bug | effect | status |
|---|---|---|---|
| 1 | The Pointer port lacked HAB's benchmark-date line | denial-easy-16 (11-12) used the real date, judged the deadline expired and chose Write Off; solved after the fix | **fixed 11-15** |
| 2 | Casefile harvest captures the page once per batch of clicks | intermediate tabs are lost (emr-easy-20: authorization dates never reached the planner) | open |
| 3 | The casefile read-only guard blocks navigation to the payer request form | form options never captured (emr-medium-16/18) | open |
| 4 | ClosureFirst: fill and submit merged into one action; post-processing then ran the form checkpoint before the fill, and dropped a constraint's next-step text | wasted wall time (emr-hard-2); lost "obtain signature" (fax-hard-4) | open |
| 5 | The casefile auditor read values from the operator's log rather than the page, and had no fallback note after a block | denial-medium-2 blocked, with no note written | block fixed in v2; fallback note untested |

## 9. Recommendations (ordered by how many open failures they address)

These count against the failures that are still open in each arm's latest version:
- Pointer rerun: 3.
- ClosureFirst test: 5.
- casefile: about 6 on dev30, estimated from v1 pointer10 + v2 dev20 + v3check, not a measured run.

| # | change | addresses | arms |
|---|---|---|---|
| 1 | **Required contents for every written field.** A header with patient, MRN/DOB, the internal record ID, claim, codes and amount. Then "Next step: who + what", and explicit gates for dependent items ("hold X until Y is approved"). Check the elements before submitting. | denial-hard-8 (all 3 arms), fax-hard-4, denial-hard-6, denial-easy-17, emr-easy-20: about 7 open episodes | all |
| 2 | **Read before you write.** Pull the text of each document or tab into a case file. Each free-text field names its source facts. A list item counts only once it shows in the form. Every factual claim in payer-facing text must trace to something read. The planner gives criteria, never field text. | emr-medium-17 ×2, Pointer's fabrication in denial-hard-8 | Pointer, ClosureFirst; **casefile before its 27B-operator run** |
| 3 | **Shared disposition table.** Keyed on denial group/family × evidence state × pre/post-service, with separate remedy windows. Read all options first. A status option only after the action has been seen. | denial-easy-4, denial-easy-16, denial-easy-17 | port casefile's v2 table to Pointer and ClosureFirst; extend it |
| 4 | **ClosureFirst time budget.** Fold bookkeeping into action calls; split fill and submit, with the checkpoint after the fill; read a field's max length before typing; show remaining time and reserve it for the final commit. | denial-hard-8, emr-hard-2 (timeouts) | ClosureFirst |
| 5 | **Casefile harvest fixes.** Capture the page after every action; allow navigation-only links so form option lists get captured; never change a default the work order doesn't mention. | emr-easy-20; prevents repeats of the emr-medium-16 class | casefile |
| 6 | **Independent decision check.** A reviewer re-derives the disposition and form choices from the evidence, without the work order, and compares. | the verification gap behind 33 of 38 failures | all |
| 7 | **Reporting.** Show scores with and without the 3 disputed tasks (emr-medium-18, denial-easy-8, denial-medium-2); don't tune to them. Fix the ClosureFirst detection metric to count real self-detection only. | measurement | all |

## 10. Limitations
- **Small samples, single trials.** Most runs are 10–20 tasks with one attempt each. Task-level differences between
  arms are not statistically significant, and part of the change between runs is run-to-run variance. Example:
  Pointer went from 4/10 to 7/10 between 11-12 and 11-16, partly because of the date fix.
- **Dev results are optimistic.** casefile v2 and v3 were tuned on the tasks they were scored on, and pointer10 was
  used while designing casefile. Only the held-out test105 set will give an unbiased number.
- **Classification is judgment.** Root causes were assigned by reading traces. Where two causes interact (for
  example a wrong decision plus a short step budget), both are listed, but only the primary one is counted.
- **The v1 casefile playbook text is not archived.** Statements about v1 rules come from work orders quoting it.
- **Not like-for-like.** The arms differ in models and observation mode (Opus with page text vs Sonnet + 27B on
  screenshots), so model and architecture effects are confounded. §4–§5 point to the model as a major factor.

---

*Supporting files in this folder:*
- `README.md`: the working analysis, including corrections to earlier run notes
- `episodes.csv`: one row per failed episode
- `failed_subtasks.csv`: all 73 failed subtasks
- `run_summary.csv`: totals per run
- `runs/*.md`: per-episode evidence with quoted agent output and step numbers
- `extract_failures.py`: rebuilds `failed_subtasks.csv` and `run_summary.csv`
