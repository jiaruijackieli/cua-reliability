# Lab notebook: 2026-11-17 → 2026-11-22

Two threads: (A) the **casefile** architecture on HealthAdminBench (HAB), now moved to an all-open-model (Qwen3.8-27B) variant, and (B) a **long-horizon failure study** testing whether retrieval decays as the context grows.
Times are UTC unless marked "local" (the Mac runs on PST). Every experiment reports the five metrics: success, time, cost, detection, recovery.

---

## Where things stood on 11-17
- Casefile (all-Opus 5.5) on HAB dev20 v2: **12/20 solved, 92.0% subtask, $4.04/task, ~10 min/task**. dev30 combined (v1): 18/30.
- The goal set on 11-15 is a high-accuracy HAB architecture that would hold up in real use. We tune on dev30 and report on the held-out test105.
- The planner was 59% of casefile cost (decide $1.38, reconcile $0.51, review $0.50 per task).

---

## 11-17 — Planner cost cut, offline replay tooling, all-27B variant, live viewer

**Planner cost cut (built and smoke-tested, not yet run at scale)**
- Diagnosis: there were 5 Opus planner calls (3 drafts, reconcile, review), all at `xhigh`. Each one re-wrote the ~42k-token evidence prefix to the cache, because the system prompts differed and the drafts started in parallel.
- Change 1, `planner_layout=shared`: every planner call uses one `PLANNER_SYSTEM` and the same 2 tools. Role rules go after the cached evidence. Drafts 2..K start once draft 1 is streaming.
- Change 2, `evidence_diff=1`: each screen is sent as `@@` hunks against the closest of the last 12 screens. It is lossless on all 57 saved episodes and comes to 64% of full size.
- `planner_layout=legacy evidence_diff=0` reproduces the old prompts byte for byte.
- New runner flags: `--planner-layout`, `--evidence-diff`, `--decide-effort`, `--draft-model`.
- Smoke on emr-hard-13: 1 cache write and 4 reads. Planner cost went from **$1.46 to $1.19**. Estimated per-task cost goes from ~$2.40 to ~$1.50. Output tokens are now ~70% of planner cost.
- Levers that trade accuracy for cost are built but OFF: Sonnet drafts, 2 drafts, and effort `high`.

**Offline planner replay (built, NOT run)**
- `scripts/casefile_decide_replay.py` and `casefile_decide_judge.py` (Opus rubric judge). Estimated ~$120 for 4 arms.
- **Decision: no replay.** Validating in the next dev20 run instead.

**All-27B casefile (`--planner open`)**
- Every role runs on Qwen3.8-27B: drafts, reconcile and review join harvest, execute, audit and final_audit. No Claude calls at all.
- The shared layout puts the output/schema instruction last, so vLLM's prefix cache reuses system + evidence across calls.
- The planner output budget is min(32768, what fits in 131k). Planner roles get a nested JSON shape check.
- Expected cost: GPU only, ~$7–10 for dev20 plus ~$1 for the judge.
- Known risk: in the Opus casefile, 18 of 21 failures started in decide, and decide is now the 27B.

**Live viewer (local 11-17 evening)**
- `infra/hab_live_view.sh` and `research/scripts/hab_live_view.py` serve a read-only page on the host showing each task's latest screenshot, opened over an SSH tunnel.
- It works for the pointer, closurefirst and casefile arms. It lives outside `~/research` on the host, so the experiment code is untouched.

---

## 11-18 → 11-19 — RUN `casefile-qwen-hab-dev20-20261118` (all-27B, dev20)

**Setup**
- Went with all-27B over Opus-planner + 27B-operators.
- Host A (g7e, RTX PRO 6000 Blackwell 96 GB), tmux `casefile`, `PLANNER=open`, `TASKS_FILE=hab_dev20.json`, 8 envs, 10 h hard stop, self-stops at the end.
- The first launch failed on an import bug in the smoke script (kept in `failed-launch-1/`). After the fix it was relaunched, and tasks started **02:51 UTC 11-19**.
- The paired comparison is against `casefile-hab-dev20-v2-20261115` (all-Opus).

**Interim check, 07:45 UTC 11-19** (13/20 scored)
- 8/13 solved and 84.8% subtask, against Opus v2's 10/13 and 98.6% on the same 13 tasks.
- vLLM was saturated (~170 tok/s). Tasks took 97–276 min.
- Harness bug seen: the 27B often emits valid JSON followed by trailing text, which caused an "Extra data" parse failure. This happened 10× across 5 tasks and aborted emr-hard-3 attempt 1. One decide call ended with finish=length.

**End of run**
- fax-medium-5 took 31 steps (last screenshot 08:06 UTC). It then hung after a Playwright driver EPIPE crash and never wrote turns.jsonl or a result.
- The suite sat idle until the **10 h hard stop (exit 143, 13:03 UTC 11-19)**. The host self-stopped.

---

## 11-20 → 11-21 — Results, failure read, harness fixes, viewer

**FINAL result (19/20 scored; fax-medium-5 lost to the hang)**

| metric | all-27B casefile | all-Opus casefile v2 (same 19) |
|---|---|---|
| task success | **12/19 (63%)** | 11/19 (58%) |
| subtask score | 85.8% | 91.6% |
| time / task | 125 min mean (128.8 median) | ~10 min |
| cost / task | **$1.82 (GPU only, $0 Claude)** | $4.04 |
| detection | 57% (4/7), strict 0/7, false alarms 0/12 | — |
| recovery | 50% (4/8) | — |

- Paired: the 27B **gained 5** tasks: denial-easy-17, emr-easy-2, emr-hard-10, emr-medium-16, and emr-medium-18 (its first solve in any run). It **lost 4**: denial-hard-13, denial-medium-12, emr-hard-3, emr-medium-3. **McNemar p = 1.0**, so no significant difference in either direction.
- About 1/2 the cost, but about 12× slower.
- Where it lost points:
  - **180-min wall limit (4 tasks):** denial-hard-6 (.33), denial-medium-12 (.38), emr-hard-3 (.96), denial-hard-19 (1.0, solved anyway). Speed is now the main failure cause.
  - **Step cap:** emr-easy-20 (.50) hit the 20-step cap before writing its note.
  - **Never submitted the Payer A form:** emr-medium-3 (.45).
  - **Disposition judgment:** denial-easy-8 (CO-96 → Transfer to Patient, a known benchmark-convention task) and denial-hard-13.
- Open-model load: 41.4 calls/task, 7 unusable answers re-asked. The judge (gpt-5.4 on Bedrock) made 228 calls.
- Report bug: the `report.md` header says "planner Opus 5.5". That is only a label (Claude spend was $0) and is fixed in the report script.
- Results are local in `testing_results/casefile-qwen-hab-dev20-20261118/`.

**Harness fixes (local, tested, NOT yet run on the host)**
1. `llm.parse_json_answer` now raw-decodes every top-level object after `</think>` and takes the last one that has the required keys. Bad reply tails are saved (`bad_answer_tail`, `executor_calls`). The finish=length re-ask now tells the model it was cut off.
2. A hang watchdog in `scripts/hab_casefile.py`:
   - A task is killed and relaunched once (`--hang-restarts`) if it has no Playwright `run-driver` descendant for 10 min (`--driver-grace-min`), or if it is older than (retries+1)×wall+30 min.
   - On a second hang it gets a score-0 stub (outcome `harness_hang`), so it stays in the denominator.
3. The `casefile_hab_report.py` header names the real planner and lists tasks that were planned but not scored.

**Screenshots pulled:** all 663 PNGs are local (623 casefile step shots + 40 HAB trace shots). Host A was restarted for the pull and stopped again. `pointer_hab_host.sh pull --with-png` breaks on macOS bash 3.2 (empty array + `set -u`), so I ran rsync directly.

**Step viewer + interaction record**
- `scripts/casefile_viewer.py` writes a `viewer.html` per task plus an index. It is built for the 27B run and all 4 Opus casefile runs.
- Per turn it shows the screen the model got, what it said, the audit result, and each action (kind, element, typed text, result).
- Action mix in the 27B run: click 536, fill 135, scroll 21, wait 11, click_xy 10, back 7, press 6. There is no drag.
- New runs will also record each action's target box/point, act_SSS_N.png before and act_SSS_after.png after each action, and a live `actions.jsonl`.
- `turns.jsonl` is flushed at every observe. Audit turns no longer overwrite the step's screenshot.
- None of this is shown to the model. `pointer_hab_host.sh pull` now fetches PNGs by default and builds the viewer.
- Tests: `tests/test_hab_casefile.py`, **47 pass**.

---

## 11-21 → 11-22 — Long-horizon failure study (`research/long_horizon/`)

**Question:** do long-horizon agents fail because retrieval gets harder as the context grows?
**Verdict: NOT supported.** Full write-up: `research/long_horizon/REPORT.md`.

**Study 1: 170 real OSWorld episodes, labeled by Sonnet 5.5 ($8.61)**
- Sources: baseline-1025 (27B / UI-Mate-9B / Qwen3.5-9B), pointer-multi30, closurefirst-multi30, and the two V2 10-task runs.
- Decisive cause for the 61 failed baseline episodes:
  - execution obstacle: 19
  - plan or knowledge: 17
  - **all memory causes: 15** (retrieval miss 5, trusted a false claim 5, lost progress 4, redundant re-verify 1)
  - other: 10
- **There is no length trend.** Memory events run at ~2–3 per 100 steps, flat from 8k to 40k prompt tokens. For the 9B the rate falls over the episode.
- **Memory failures are short-range self-copying.**
  - 9B loops at gaps of 0–2 steps: it says "I'm stuck in a loop…" and then repeats the same action 30×.
  - UI-Mate shows copy drift: it records `bbbad` and later re-states it as `bbbda`.
- Cross-architecture evidence goes against the hypothesis. Pointer runs *longer* prompts than the baseline (median 24k vs 17k) with the same 27B executor, yet scores 89.1% vs 59.6%.

**Study 2: controlled text probe on Claude (~$46 on Bedrock)**
- Fictional records with distractors, then filler, then an empty sheet to fill in.
- Grid: 4 eviction/provenance conditions, 144 trials per model, 2k–133k tokens.
- Sonnet 5.5 recalled 100% in every cell. Haiku 5.5 recalled ~95%, flat, and its misses are scoring artifacts.
- Neither model ever re-verified (0/144 each).

**Study 3: the same probe on the real executors (host A, 06:06–07:37 UTC 11-22, ~$5, host stopped afterwards)**
- **Qwen3.8-27B: 0 wrong values out of 5400, 100% recall up to 105k tokens.**
- Qwen3.5-9B: 0.13% wrong values, with no length trend. Its failures are repetition degeneration (7/144, flat across lengths) and a premature `done()`. Wrong recall is not among them.

**Prior art:** both mechanisms are already published: context rot / NoLiMa for retrieval decay, and self-conditioning (Sinha et al., ICLR 2026; DeLoop 2026-10). The contribution here is a measurement on real computer-use trajectories, not a new mechanism.

**Caveats:**
- Study 1 uses one LLM labeler with no screenshots.
- The probe is text-only, so it does not test *perception*. HAB misreads like J06.9 → "306.9" are real.

**Spending note (11-21):** about $55 of Bedrock went to this study, more than planned, because the run launched before I had checked the estimate. New rule: pilot at ≤$1–2 first, then decide with an estimate and cheaper options in hand.

---

## State as of 11-22
- **Host A is STOPPED.** Its IP changes on every start, so update `infra/.pointer_hab_host.json` after restarting it.
- There is no NOTES.md yet for `casefile-qwen-hab-dev20-20261118`.

## Open items / next
1. Re-run the all-27B casefile (or just its 4 wall-limited tasks plus fax-medium-5) with the parse fix and watchdog. Wall time is now the biggest loss, so options are a longer wall, fewer drafts, or lower thinking budgets.
2. Run the Opus-planner + 27B-operator variant with the 11-17 cost cut (est. ~$1.50/task Claude).
3. Freeze an architecture and run held-out **test105**. That is the result that counts for the real-world claim.
4. Long-horizon follow-ups:
   - a self-copy intervention: strip the agent's own past reasoning at loop onset;
   - a perception probe.
   Both need screenshots saved on OSWorld runs.
