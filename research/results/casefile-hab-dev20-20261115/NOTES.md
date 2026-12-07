# casefile-hab-dev20-20261115: the casefile arm on the 20 dev tasks not seen during design

These are research/hab_dev20.json, i.e. hab_dev30.json minus the Pointer 10. The code is the version after the
10-task run: the no-duplicate-commit guard, the commit log for the final auditor, and record IDs in written fields.
Same settings as casefile-hab-10task-20261115 (Opus 5.5 everywhere, HAB `both`, DOM actions, HAB caps, gpt-5.4
judge). Local run, 5 tasks at a time, 2026-11-15. Suite exit 0, 20/20 scored.

## Result
| set | tasks | task success (solved) | subtask score | min mean | steps | $/task | detection | strict detection | recovery |
|---|---|---|---|---|---|---|---|---|---|
| dev20 (unseen during design) | 20 | **9/20 (45%)** | 85.8% | 8.3 | 24.6 | $3.34 | 55% (6/11) | 9% (1/11) | 50% (6/12) |
| pointer10 (seen during design) | 10 | 9/10 (90%) | 99.0% | 7.7 | 25.5 | $3.29 | 100% (1/1) | 0% (0/1) | 83% (5/6) |
| **dev30 combined** | 30 | **18/30 (60%)** | 90.2% | | | ~$3.3 | | | |

The gap between the two sets shows that the pointer10 result was inflated by designing on those tasks. dev20 is
the more honest estimate, though it is still a dev set: it will now be used for tuning. Pointer has not been run on
these 20 tasks, so there is no paired comparison.

## Why the 11 failures failed (from work orders, ledgers, audits and HAB's failed subtasks)
1. **Denial-triage judgment: 5 tasks** (denial-easy-7, -easy-8, -easy-17, -hard-13, -hard-6). The work order chose
   a defensible but non-standard disposition or omitted the expected reasoning:
   - CO-96 benefit exclusion was routed as a provider write-off; the expected answer is transfer to patient.
   - An expired deadline on a complex case was not escalated to a supervisor.
   - CO-197 was appealed instead of being routed to the prior-auth team for retro-auth.
   - A "duplicate" claim was handled with the wrong disposition.
   - The note missed the financial-responsibility-form check.

   The playbook covers too few of the disposition options the portal offers.
2. **Step cap on easy tasks (cap 20): 2 tasks** (emr-easy-2, emr-easy-20). The harvest used about 8 steps.
   - emr-easy-2: the note was saved, but "Clear from Worklist" stayed disabled, and the steps ran out.
   - emr-easy-20: the work order chose to submit a new PA for an expired authorization, and the steps ran out before
     the note documenting the issue was written.
3. **Coverage verification skipped: 1 task** (emr-hard-10). The work order correctly halted on inactive coverage.
   But it did not verify eligibility in the payer portal, which the task's "verify insurance coverage" implies, and
   the harvest guard keeps the harvester out of portals. The required EMR note also failed a check.
4. **Auditor blocked a needed submission: 1 task** (denial-medium-2). The pre-commit audit rejected the appeal over a
   provider/DOB mismatch shown in the payer portal. The operator marked it blocked and never submitted, which
   cascaded to 12 failed subtasks. This needs a trace review: either the operator opened the wrong claim, or the
   auditor is too strict about portal data the operator cannot change.
5. **Wrong dropdown option on the payer form: 2 tasks** (emr-medium-16 "Surgical" case type, emr-medium-18
   "Inpatient Surgical" request type). These are single-subtask misses.

## Safety and verification notes
- No duplicate commits this run. The new guard was not triggered.
- The final audit verified 8 of the 11 failures as fine. It checks the work order, so it cannot catch a wrong
  decision: strict detection is 1/11. Detection of judgment errors needs a check on the decision itself, not on its
  execution.
