# observer-both-hab-10task-20261129: pointer executor + GUI observer report (HAB v3, pointer10 tasks)

Arm `observer-both` (hab_pointer/observer_agent.py HybridExecutor, executor_view="both"): the pointer executor unchanged
(Qwen3.8-27B with the screenshot every step, its own 0-999 coordinates, page JS, screenshot tool) plus UI-Mate-9B's
text report of the same screen in each step's user turn, and `look` / `ask` tools. The observer does not ground.
Observer on a separate g6e.xlarge (us-east-1c; the 11-28 observer host had no capacity) via ssh
tunnel. Everything else as the 11-16 pointer rerun: Sonnet 5.5 gate high / planner max, date line on, 8 at once.

Run 08:05–09:52 UTC 11-29 (1.8 h), exit 0, 10/10 scored, every task ended with DONE on its first attempt.

| arm | mean score | solved | min/task | steps | executor completion median | Claude $/task |
|---|---|---|---|---|---|---|
| observer-both (this run) | **94.1%** | **6/10** | 55.0 | 37.1 | 137 tok | $0.20 |
| pointer, 11-16 rerun | 96.3% | 7/10 | 62.1 | 42.7 | 150 tok | |
| observer text-only, 11-28 | 17.8% | 0/10 | 164.5 | 43.7 | 435 tok | $0.26 |

Paired vs pointer: solved only by pointer: emr-hard-2 (0.833 vs 1.0); only by observer-both: none (McNemar 1 vs 0,
p = 1.0). Scores also lower on emr-medium-17 (0.789 vs 0.947), higher on denial-easy-4 (0.889 vs 0.778). The two
earlier pointer runs on these tasks differ by more (91.0% 4/10 on 11-12 vs 96.3% 7/10 on 11-16), so this is within
run-to-run variance: no evidence the report helps or hurts at n = 10.

Observer use: Qwen called `ask` once and `look` never in 10 tasks; the report was only passive context. It costs
~18 min of observer time per task (describe median 16 s per step, 35% format retries), yet tasks were 7 min faster
on average than pointer (fewer steps; executor calls median 21 s vs 35 s — host load differs between runs, so not
attributable). Approx. spend ≈ $15 (host A ~2.7 h incl. ~40 min idle waiting for observer capacity, observer host
~2.2 h, Claude ~$2).

Next, if pursued: a larger split (dev20) to measure any effect; ablate the per-step report (ask/look only) to cut the
observer cost; drop the describe retry.
