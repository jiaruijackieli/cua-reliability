# pointer-5task-20261026

Pointer harness port (research/pointer_harness; upstream github.com/Pointer-so/OSWorld@1c4c9f2, blog pointer.ai/blog/sota):
feasibility gate + milestone planner on Claude Opus 5.5 (Bedrock; gate effort high, planner max), one all-tools executor on
Qwen3.8-27B (vLLM, host A g7e.2xlarge). 50 steps, 90 min timeout, 5 envs, same 5 tasks as closure-5task-20261026.
Ran 05:08–06:20 UTC 2026-10-26, exit 0, 5/5 evaluated, 0 infra errors. The gate had **no web_search/web_fetch** in this run
(Parallel key added afterwards). Verifier off, as in upstream's reported runs.

## Results
Headline = tasks not tagged `"proxy": true` (proxy tasks are excluded from all runs from now on; see below).

| task | pointer | none (10-26) | closurefirst (10-26) |
|---|---|---|---|
| 91190194 GIMP crop | **1** (27 steps, 14 min) | 1 | 0 |
| bb83cab4 Impress → docx | **0.988** (7 steps, 49 min) | 0 | 0 |
| *proxy-tagged, not counted:* | | | |
| 5990457f Scholar → xlsx | 0 | 0 | 0 |
| 67890eb6 ACL awards → xlsx | 1 | 0 | 1 |
| d1acdb87 HK restaurants → xlsx | 0 (50 steps) | 0 | 0 |

| metric (2 kept tasks) | pointer | none | closurefirst |
|---|---|---|---|
| success (mean score) / solved | 99.4% / 1 | 50% / 1 | 0% / 0 |
| min/task (mean) | 31.7 | 27.1 | 71.2 |
| steps/task | 17 | 41 | 50 |
| executor LLM calls/task | 33 | 41 | 56.5 |
| executor tokens in/out per task | 1.07M / 28.5k | 0.78M / 14.1k | 2.32M / 66.7k |
| Claude $/task (gate + planner) | $0.56 | – | $0.04 |
| GPU $/task (host-hours share) | $0.80 | $0.45 | $0.45 |
| error detection / recovery | 0% (no failures flagged) / – | 0% / – | 0% / – |

All 5 tasks incl. proxy-tagged: pointer 59.8% (2 solved + 0.988), none 20% (1), closurefirst 20% (1).
n = 2 (or 5): nothing is significant (McNemar p = 1.0). Full tables: pointer-report.local.md.

## What happened
- **Gate**: all 5 feasible (correct; none is an impossible task), 2–6 probe calls, 10–42 s.
- **Planner** (Opus 5.5, effort max): 53–404 s per task, most of the Claude cost. 4–6 state-style milestones.
- **91190194**: launched GIMP from the terminal, Rectangle Select at (0, 256) 1233×1024, Crop to Selection, Export As,
  then checked the file's size and pixels with code. Mostly GUI (7% code calls).
- **bb83cab4**: done mostly in code (71% of state-changing calls): python-pptx extraction, python-docx write, cross-check,
  reopened in Writer. LLM calls took ~6 min each early on (long thinking over large slide dumps); 0 GUI steps for the first
  ~25 min of execution. 0.988, not 1: the grader's text comparison found a small difference.
- **5990457f**: Scholar blocked the AWS desktop; the executor got LeCun's profile through the Wayback Machine and wrote
  current numbers (391,313 citations, h 154). The grader, also blocked, fell back to the task's stale backups (345,074 /
  147), so 0: the stale-answer failure the Pointer blog describes.
- **d1acdb87**: out of steps (50) while filling the sheet; no done/fail.
- No calls to nonexistent tools, no context compactions, no format failures; the agent installed missing Python
  packages itself (openpyxl, python-pptx/docx) as Pointer's prompt expects.

## Caveats
- The executor's `done` is never checked: "error detection" counts only self-reported failures, and there were none.
  Upstream's verifier exists but is off in their reported runs (and here).
- Pointer's code tools don't use env steps (20 LLM turns per step), so "steps" is not comparable across arms one-to-one.
- Arms ran at different times (none/closurefirst 02:07–03:27 UTC with 10 envs each in parallel; pointer with 5 envs),
  so the GPU $ share and wall-clock are only roughly comparable.

## After this run
- Proxy-tagged tasks removed from every task list; pilot_multi30 refilled to 30 from its seeded draw. The 5-task set is
  now 91190194 bb83cab4 a82b78bb 3680a5ee 69acbb55 (3 never run by any arm).
- Gate web_search/web_fetch restored (Parallel key in OSWorld/.env); needs `parallel-web` + the key on host A.
