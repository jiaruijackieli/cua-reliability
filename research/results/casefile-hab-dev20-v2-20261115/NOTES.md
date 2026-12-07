# casefile-hab-dev20-v2-20261115: casefile v2 on the same 20 dev tasks

The v2 changes come from the dev20 v1 failure analysis (casefile-hab-dev20-20261115/NOTES.md):
- a decision-review stage (an independent Opus xhigh QA pass over the reconciled work order);
- a fuller denial-disposition playbook (transfer to patient, routing to prior auth, escalation, true vs false
  duplicates, linked denials);
- a coverage-verification rule;
- read-only payer-portal lookups and dropdown-option capture in the harvest;
- a step budget given to Decide, with the harvest share at 35% on 20-step tasks;
- the pre-commit auditor classifies problems as fix, discrepancy or blocking.

Settings are otherwise identical. Local run, 5 at a time, 2026-11-15. Exit 0, 20/20 scored.

## Result (same 20 tasks; v2 was tuned on them, so the gain is optimistic)
| version | solved | subtask score | min mean | steps | $/task | detection | strict detection | false alarms | recovery |
|---|---|---|---|---|---|---|---|---|---|
| v1 | 9/20 (45%) | 85.8% | 8.3 | 24.6 | $3.34 | 55% (6/11) | 9% (1/11) | 0% (0/9) | 50% (6/12) |
| **v2** | **12/20 (60%)** | **92.0%** | 10.4 | 25.5 | $4.04 | 25% (2/8) | 0% (0/8) | 8% (1/12) | 78% (7/9) |

Paired: 3 tasks were gained (denial-easy-7, denial-hard-13, denial-medium-2) and none were lost. Among unsolved
tasks, 3 improved (emr-hard-10, emr-easy-20, denial-hard-6) and emr-easy-2 got worse (0.50 to 0.25). The review
stage changed the work order on 18/20 tasks (median 3 fixes). dev30 with v2 on these 20 is 21/30; the pointer10
part is the v1 run.

## Remaining failures
- **Note category (emr-easy-2, emr-hard-10), mechanical.** The operator saved the note under "Administrative". HAB's
  check (agentActions.addedAuthNote) only counts the "Authorization Determination" category, which is also
  apparently what enables "Clear from Worklist" (emr-easy-2 then ran out of steps). Fixed after this run: a playbook
  rule that notes documenting authorization work stay in the authorization category.
- **Case/request type (emr-medium-16 "Surgical", emr-medium-18 "Inpatient Surgical").** An epidural steroid
  injection was filed as an outpatient/medical case. Fixed after the run: CPT surgery-section codes (10021-69990)
  are surgical/procedural cases.
- **emr-easy-20.** The note did not name the expired authorization (1 subtask).
- **denial-easy-8 (convention disagreement, NOT tuned).** On CO-96 benefit exclusion with no signed waiver on file,
  the agent wrote it off as provider liability. HAB expects "Transfer to Patient". Billing a patient on a CO-group
  denial without an ABN/waiver is generally not allowed, so the rule was left as is.
- **denial-easy-17.** The note does not say the financial-responsibility form was verified.
- **denial-hard-6.** The note does not sequence the DEN-039 appeal after the DEN-037 retro-auth.

## Cost
$4.04/task (+$0.70 over v1, mostly from the review stage at xhigh). 10.4 min/task.
