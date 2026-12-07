# Why do long-horizon agents become unreliable? Test of the "retrieval decays with context" hypothesis

*2026-11-21/22. Code: `collect.py`, `label_episodes.py`, `probe.py`, `run_qwen_probe.sh`, `summarize.py`. Data in `data/`. Spend: labels $8.61 + Claude probe ≈$46 (Bedrock) + host A 06:06–07:37 UTC 11-22 ≈$5.*

## Hypothesis tested
Agents fail on long tasks because task-relevant information becomes harder to retrieve as the context grows.

## Verdict
**Not supported, either in our real trajectories or in a controlled probe on four models, including the real 27B and 9B
executors.** In our regime, failures come mainly from
execution obstacles and wrong plans. The memory failures that do occur are mostly short-range. The agent **copies or
re-states its own previous output** in place of the current evidence: self-imitation loops, copy drift, and trusting
its own false claims. Distance and token count are not the issue. Prior art already covers both "retrieval decays"
(NoLiMa, context rot, PI-LLM) and "self-conditioning" (Sinha et al., ICLR 2026; DeLoop, 2026-10). What this study
adds is a measurement on real computer-use trajectories, not a new mechanism.

## Study 1: 170 real OSWorld episodes, labeled (Sonnet 5.5, neutral taxonomy)
Runs: baseline-1025-fixed (27B / UI-Mate-9B / Qwen3.5-9B), pointer-multi30-1027, closurefirst-multi30-1102, both V2 10-task runs.
The labeler was validated on d1acdb87, which was hand-read first, and matched the hand reading.

Decisive cause, 61 failed baseline episodes: execution_obstacle 19, plan_or_knowledge 17, **all memory causes 15**
(retrieval_miss 5, trusted_false_claim 5, lost_progress 4, redundant_reverify 1), other 10.

- **There is no length trend.** Memory events run at about 2–3 per 100 steps, flat from 8k to 40k prompt tokens and across
  step bins. For Qwen3.5-9B the rate *falls* over the episode (4.8 → 1.7 per 100 steps).
- **Memory failures are short-range.** Gaps for Qwen3.5-9B lost_progress are 0–2 steps (445 steps burned). Its retrieval
  misses are at gaps of 1–4 steps. The typical form is a verbatim self-copy: "I've been stuck in a loop… I need to break
  out", then the same action 30 more times.
- **Copy drift is the long-range kind** (UI-Mate, gaps 6–34). In 1f18aa87 the agent records `bbbad`, later re-states it
  as `bbbda`, and then uses the corrupted copy.
- **Distrust of its own notes is real but rare.** In d1acdb87 (27B) the agent recalls all 15 values correctly, says
  "I didn't take screenshots… relying on my memory", re-gathers for 16 steps (identical values) and hits the cap. That
  is 1 decisive case in total, and 25 steps across 7 episodes.
- **The cross-architecture evidence goes against the hypothesis.** Pointer has *longer* prompts than the baseline (median
  24k vs 17k, max 68k) with the same 27B executor, yet scores 89.1% vs 59.6%.
- The real agents never exceeded 44k tokens (images_to_keep=5), so very long contexts were not observed.

## Study 2: controlled probe (fictional records, so nothing can be answered from parametric memory)
This replays the d1acdb87 situation. K records are gathered from a maps page with distractors, then F filler steps,
then an empty sheet. The 4 evidence conditions are keep_all, evict_prose (the real harness), evict_ledger, and
evict_tagged (provenance tag). Grid: K∈{5,20} × F∈{0,160,400} × 6 seeds × 4 conditions = 144 trials per model,
covering 2k–133k tokens.

| model | recall (all cells) | re-verify decisions |
|---|---|---|
| Sonnet 5.5 | 100% in every cell, up to 133k tokens | 0/144 |
| Haiku 5.5 | ≈95% raw, flat; all 9 sub-0.9 trials are scoring/truncation artifacts | 0/144 |

So for Claude-class models, the length of an agent-shaped context did not change retrieval, up to 133k tokens.
Eviction of the source observation did not change it either, and neither did provenance tags. The provenance
hypothesis behind the re-verification episode is not supported here either.

Scorer note: Haiku treats the recall question as a prompt injection (it arrives inside an observation) and types the
rows into the cell using literal `\t`. The `_rescored.json` files hold the corrected scores. decision_text was saved
truncated to 1,500 characters.

## Study 3: the same probe on the real executors (host A, vLLM, 11-22)
The same seeds and records as the Claude run. F∈{0,160,320}, because 400 would not fit the 131k window, so the
longest cell is ≈105k tokens. Sampling as in the baseline harness: temperature 0.6, top_p 0.95, thinking on.

Value-level scoring counts how many of the values a model wrote were wrong. Rows it never wrote are counted separately.

| model | values written | wrong values | trend with length | re-verify | other failures |
|---|---|---|---|---|---|
| Sonnet 5.5 | 5400 | 0 (0.00%) | none | 0/144 | none |
| Haiku 5.5 | 5274 | 13 (0.25%) | none (0.5% / 0.3% / 0.0%) | 0/144 | treats the recall question as prompt injection (behavioural) |
| **Qwen3.8-27B** | 5400 | **0 (0.00%)** | none, 100% recall in all 144 trials up to 105k | 0/144 | none |
| Qwen3.5-9B | 5271 | 7 (0.13%) | none | 0/144 | 7/144 degenerate repetition (2/3/2 at F=0/160/320); one-row-only outputs; 1 `done()` on an empty sheet |

**The 27B, the executor behind every failing run in Study 1, retrieves its own notes perfectly at 105k tokens.**
The 9B's failures in the probe are the same type as in its real trajectories: repetition degeneration and premature
done. They are not wrong recall, and they do not grow with length.

## Caveats
- The labels come from one LLM labeler with no screenshots. Execution and perception may be confused with each other.
- The probe is text-only. Real agents must also *perceive* the fact from a screenshot first. That is not tested here, and
  in HAB the misreads (J06.9 → 306.9) are real.
- The probe tests retrieval of facts the agent wrote itself. It does not test perception from screenshots or
  multi-update state (proactive interference).

## Next (not run)
1. A self-copy intervention: at the onset of a real 9B loop, strip the agent's own past reasoning text (keeping
   actions and observations) and see whether the loop breaks. This needs saved screenshots, which OSWorld runs do not
   keep. Turn on screenshot saving for the next run.
