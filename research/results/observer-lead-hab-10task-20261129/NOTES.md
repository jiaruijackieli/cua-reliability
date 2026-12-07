# observer-lead-hab-10task-20261129: executor reads the page from the observer, screenshot only to aim (HAB v3, pointer10)

Arm `observer-lead` (hab_pointer/observer_agent.py ObserverLedExecutor, executor_view="lead"). Idea (11-29): Qwen
 should lean on the GUI model to understand the page and only use the screenshot to make clicks, drags and other
interactions land accurately. Differences from observer-both (HybridExecutor):
- prompt: UNDERSTAND the page from the UI-Mate-9B report / `ask` / `look` (values copied from them, never from the
  image); AIM with the screenshot (own 0-999 coordinates, right row/field/checkbox, drag endpoints, re-aim on "no
  visible change"). The "trust the screenshot when they disagree" rule is gone.
- each step: report first, then the screenshot labelled "for aiming"; only the newest screenshot kept (images_to_keep
  1, was 5), older steps via the 5 newest reports;
- no page JavaScript (chrome_cdp: 51 read calls in observer-both); `screenshot` tool described as aiming only.
Everything else as observer-both: Sonnet 5.5 gate high / planner max, date line on, 8 at once, UI-Mate-9B on a
separate g6e.xlarge (started on the 4th capacity retry) via ssh tunnel.

Run 18:31–20:45 UTC 11-29 (2.2 h), exit 0, 10/10 scored, every task ended with DONE on its first attempt.

| arm | mean score | solved | min/task | steps | exec input | clicks "no visible change" | Claude $/task |
|---|---|---|---|---|---|---|---|
| observer-lead (this run) | **95.3%** | **6/10** | 56.9 | 50.6 | 3.16M tok | 72/314 = 23% | $0.20 |
| observer-both, 11-29 | 94.1% | 6/10 | 55.3 | 37.1 | 2.92M tok | 24/224 = 11% | $0.20 |
| pointer, 11-16 rerun | 96.3% | 7/10 | 62.4 | 42.7 | | | |

Per task (lead / both / pointer): denial-easy-4 1.0 / 0.889 / 0.778 (solved only here); fax-hard-4 0.909 / 1.0 / 1.0
(lost: note omits the patient name); emr-hard-2 0.875 / 0.833 / 1.0; emr-medium-17 0.842 / 0.789 / 0.947;
denial-hard-8 0.9 in all three; the other five 1.0 in all three. Paired: vs observer-both 1 vs 1 discordant, vs
pointer 1 vs 2 (McNemar p = 1.0 both). No detectable difference at n = 10.

Failures shared with observer-both: the Payer A form's diagnosis / CPT code entries (emr-hard-2 96415, J9263, J9190;
emr-medium-17 M23.222, M25.562) and the judge items "MRI findings in clinical indication" and "appeal rationale
references CO-50". observer-both's wrong DOB in emr-medium-17 did not recur here.

Did Qwen rely on the observer? Only passively: `ask` 4x, `look` 3x, `screenshot` 3x in 10 tasks (observer-both: ask
1x, look 0x). With JS removed and one screenshot in context, its reading came from the per-step report. Cost of that:
36% more steps and twice the share of clicks the next report calls "no visible change" (UI-Mate's CHANGE line, a
proxy: it can also miss small changes). Likely causes, not separated here: no earlier screenshots to compare against,
and acting on report text whose layout it then has to find on the image.

Observer: 509 describes + 165 format retries (32%) + 4 asks, ~23 min of observer time per task.
Approx. spend ≈ $15 (host A ~2.65 h ≈ $9, observer host ~2.4 h ≈ $4.5, Claude ~$2, judge < $1).

Next, if pursued: make reading active (e.g. require an `ask` before typing any ID/code, or auto-ask the observer for
the target field's value after each `type`); images_to_keep 2 to recover before/after comparison for aiming;
the shared Payer-form code-entry failure is the largest common loss across all three arms.
