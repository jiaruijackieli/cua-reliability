# observer-hab-10task-20261128: Pointer with observing split from thinking (HAB v3, pointer10 tasks)

Arm `observer` (hab_pointer/observer_agent.py): text-only Qwen3.8-27B thinker on host A (g7e.2xlarge, 0.90 / 131072,
unchanged from pointer) + UI-Mate-9B GUI observer (describe / ask / locate) on its own g6e.xlarge (L40S) in us-east-1a,
over an ssh tunnel. Claude Sonnet 5.5 gate (high) + planner (max), benchmark date line on, 8 tasks at once, HAB step
cap, 180 min wall limit. Same 10 tasks and settings as the 11-16 pointer rerun.

Run 01:21–05:40 UTC 11-29 (4.3 h), exit 0, 10/10 scored. fax-hard-4 crashed once (attempt kept aside) and was rerun by
HAB's retry. Both hosts stopped by the run's cleanup.

## Result

| arm | mean subtask score | solved | min/task | steps | Claude $/task |
|---|---|---|---|---|---|
| observer (this run) | **17.8%** | **0/10** | 164.5 | 43.7 | $0.256 |
| pointer, 11-16 rerun | 96.3% | 7/10 | | | |
| pointer, 11-12 | 91.0% | 4/10 | 60.9 | 39 | $0.21 |

8/10 tasks ended at the wall limit, 2 at the step cap; none called done. Detection 0% (no FAIL / plan revision).
Approximate spend: host A ~4.6 h ≈ $15.5, observer host ~4.7 h ≈ $8.7, Claude ≈ $2.6, judge < $1 → ≈ $27
(estimate was $18; the overrun is the wall-time-bound tasks).

## Why it failed

1. **Grounding misses.** By the observer's own CHANGE line, 240/310 clicks (77%) produced no visible change
   (scroll 42%, hotkey 92%, type 8/12). Only 6/245 locate calls said "not found": UI-Mate is confidently a little off.
   Example emr-easy-19: "▸ General" sits at ~(200, 79) px in the 160–335 px nav column; UI-Mate's 8 clicks landed at
   x ≈ 156–167, y ≈ 93–110 (the column edge / between rows); "View →" at (1225, 663) was hit at y 627–650. The thinker
   rephrased the target each time but the same mis-grounding repeated. The pointer executor (27B with vision) does not
   show this on the same pages.
2. **Slow steps.** The thinker writes ~3× more per call without vision (median completion 435 vs 150 tokens, p90 3.7k
   vs 713; 11 calls hit the 16k cap; p90 latency 322 s vs 125 s at the same ~51k-token prompts). Each step also waits on a
   describe call (median 11–62 s; 40% needed a format retry).
3. **Reports themselves looked faithful** where checked (smoke report of the patient list was verbatim; CHANGE "no
   visible change" matched the screenshots), so the observing half works; acting through a 9B grounder is the weak link.

## Options if this direction continues

- Ground with the 27B (vision) or DOM element boxes instead of UI-Mate; keep UI-Mate only for reports.
- On "no visible change" after a click, re-locate with a crop/zoom of the region, or offset retry, before returning.
- Thinking budget cap for the thinker; describe without the retry (or a lighter format) to cut per-step latency.
