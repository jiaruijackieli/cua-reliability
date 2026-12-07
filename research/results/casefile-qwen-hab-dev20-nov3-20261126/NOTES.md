# casefile, all roles on Qwen3.8-27B, v3 rules removed — HAB dev20 (2026-11-27)

Ablation: `--v3-rules 0` / `V3_RULES=0` drops the two v3 playbook bullets (surgery-section CPT = surgical case
type; authorization-category notes) from every role's playbook. Everything else is today's code, including the
11-21 parse fix + hang watchdog that the baseline run did not have. Host A, 8 envs, 05:29–11:50 UTC 11-27 (6.3 h), exit 0, no hangs.

## Five metrics (20 tasks)
- Success: 5/20 solved (25%), 70.7% subtask
- Time: 133.9 min mean; 7 tasks hit the 180-min wall, 2 hit the 20-step cap
- Cost: $0 Claude, $1.07/task GPU (+ judge 234 calls)
- Detection 11/15 (strict 0/15), false alarms 0/5; recovery 3/14

## Paired vs casefile-qwen-hab-dev20-20261118 (all-27B, v3 rules ON), same 19 tasks
| | solved | subtask |
|---|---|---|
| v3 rules on (11-18) | 12/19 | 85.8% |
| v3 rules off (11-27) | 4/19 | 69.2% |

Gained 0, lost 8 → McNemar p = 0.008. fax-medium-5 (hung in 11-18) solved here.

Losses and cause:
- **Removed rule, direct:** emr-medium-16 (missed "Surgical" case type), emr-medium-18 (missed "Inpatient Surgical").
- **Not the rules:** emr-easy-10 (judgment: called a letter/EMR discrepancy and withheld Clear; it did pick the
  authorization note category); emr-easy-2 (20-step cap); emr-hard-13, denial-hard-19, denial-medium-9 (180-min wall);
  denial-medium-2 (note missed the knee meniscus diagnoses). emr-medium-3 improved .45 → .955 (wall before Clear).

Reading: the surgical-type rule is load-bearing (2/2 tasks it targets regress). The note-category rule showed no
direct effect here. Most of the 8-point drop comes from wall-time/step-cap failures and run-to-run 27B variance on
tasks the rules do not touch (wall hits 4 → 7), so the overall 12 → 4 drop overstates the ablation. A clean
attribution would need a rules-on rerun on today's code.
