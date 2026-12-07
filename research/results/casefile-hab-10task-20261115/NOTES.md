# casefile-hab-10task-20261115: the casefile arm on HealthAdminBench v3, the same 10 tasks as Pointer

Goal (2026-11-15): a third architecture next to ClosureFirst and Pointer that only cares about reliability
and accuracy, cost aside. Opus 5.5 for every role, page text + screenshot with element
actions, and HAB only.

The run took place locally on the Mac, against the portals on :3002, 14:3x–15:0x PT on 2026-11-15. The suite exited 0,
all 10 tasks were scored, and every task was done on its first HAB attempt.

## Architecture (research/hab_casefile)
Each role is a fresh single-turn Opus 5.5 call per step. State lives in explicit artifacts, not in a long chat.
1. **Harvest** (effort high). The harvester opens every tab, section and document of the record and downloads the
   documents. A read-only guard blocks commits, record edits, leaving the EHR and URL reloads. The page text of every
   screen is stored verbatim as evidence.
2. **Decide** (effort xhigh). Three independent work-order drafts are written from the evidence and the harvest log,
   then a reconciler merges them, checking against the evidence. Every value must be quoted or computed. Each
   deliverable has its fields, documents, commit control and an observable done-condition. A revenue-cycle playbook
   (CARC/RARC to disposition, prior-auth/DME/notes rules) is in the prompt.
3. **Execute** (high). The operator fills in the work order and keeps a ledger. Commit controls (Submit, Save, Send,
   Clear...) run only after an independent pre-commit audit of the live form against the deliverable, with no edits
   since the audit.
4. **Verify** (high). A read-only final audit checks every deliverable in the live state. Failures go back to the
   operator, for up to 2 repair rounds.

HAB setting: prompt `general` plus HAB's benchmark-date line, observation `both` (accessibility tree + screenshot),
DOM action space. One step is one model decision that acts on the page, as in HAB's multi-action mode. The cap is
HAB's per-task cap for `both`: 20 easy, 60/75 medium, 100 hard, 35/50/60 fax. There is no page JavaScript tool.
Judge: Bedrock gpt-5.4, 3-vote majority, the same as the Pointer run.

## Result (same 10 tasks, research/hab_pointer10.json)
| arm | task success (solved) | subtask score | min mean | steps | $/task | detection | recovery |
|---|---|---|---|---|---|---|---|
| **casefile** (Opus 5.5 everywhere, `both`) | **9/10** | **99.0%** | **7.7** | 25.5 | $3.29 (Claude) | 100% (1/1) | 83% (5/6) |
| pointer (Sonnet 5.5 + Qwen 27B, screenshot) | 4/10 | 91.0% | 60.9 | 39.2 | $0.88 ($0.21 + $0.67 GPU) | 0% (0/6) | 100% (1/1) |

- **Paired comparison.** casefile solved every task Pointer solved plus five more (emr-hard-2, emr-medium-17,
  denial-easy-4, denial-easy-16, fax-hard-4), and lost none. McNemar 5 vs 0, exact two-sided p = 0.0625. That is
  suggestive at n = 10, not conclusive.
- **The one failure is denial-hard-8 (0.90).** The judge failed "Appeal rationale references CO-50, claim details,
  and clinical documentation" 0/3, because the letter did not cite the denial ID DEN-014. The final audit had marked
  it verified, so strict detection is 0/1. The playbook now requires written fields to cite the record's own IDs
  (denial ID, claim number, payer references).
- **The pre-commit audit caught real errors before they were submitted:** empty login fields, a requesting provider
  the payer portal had auto-filled wrongly, and missing values. These were 5 rejections across 4 tasks.
- **Detection metric.** "Detection" counts any audit rejection on a failed episode. Strict detection counts episodes
  still flagged at the end. False alarms: 1 of 9 solved tasks (denial-medium-19) ended `failed_audit`. See the next
  point.

## Problems found (fixed after this run; not yet re-run)
1. **Duplicate commit (denial-medium-19).** The denial page does not re-display a saved disposition after you
   navigate away. The final auditor therefore judged the deliverable not done, and a repair round clicked Submit
   Disposition again. HAB still scored 9/9, but in real use this is a duplicate transaction. Fixes:
   - A deliverable can be committed only once. The guard refuses to audit an already-committed deliverable.
   - The final auditor gets a commit log with the page text right after each audited commit.
   - The auditor marks a deliverable failed only on positive evidence.
2. **Step margin (fax-easy-1).** It used 35/35 steps and was still solved. It had 5 blocked clicks and 2 navigation
   overrides. Watch for this on the 20 additional dev tasks.
3. **URL reloads (smoke tests, fixed before this run).** A URL reload resets what the app displays, which caused a
   false "not saved" verdict and a re-submission. URL navigation is now blocked in every phase.

## Caveats
- **Not a clean test.** These 10 tasks were used to design the arm: Pointer's failures on them shaped the prompts,
  and 3 of them were smoke tasks. The held-out research/hab_test105.json is the real measure.
- **Not like-for-like with Pointer.** The models differ (Opus 5.5 everywhere vs Sonnet 5.5 + Qwen 27B) and so does
  the observation mode (`both` vs screenshot only). This compares architecture + model + interface together. That
  matches the goal (accuracy only), but it does not isolate the architecture.
- **Not comparable to HAB's leaderboard.** The leaderboard headline is screenshot-only. Its accessibility-tree number
  for Opus 4.6 is 51.9% over all 135 tasks.
- **Claude $ is an estimate** at first-party Opus 5.5 rates ($4 / $20 / cache read $0.20 per MTok); Bedrock bills
  separately. Judge tokens are evaluation cost, not agent cost.
