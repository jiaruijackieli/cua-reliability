# baseline-multi30-20261025-fixed

Full rerun of the open-model baseline (Qwen3.5-9B, UI-Mate-9B, Qwen3.8-27B; policy none;
pilot_multi30, 50 steps, BF16, thinking on, temperature 0.6, single trial) after fixing every
harness bug found in the 2026-10-22 run and the 2026-10-24 parser-fix rerun. Supersedes both.

| Model | Score | Solved | 2026-10-22 score | Solved, up / down vs 10-22 (McNemar p) |
|---|---:|---:|---:|---|
| Qwen3.8-27B | 59.6% | 16 | 3.3% | 15 / 0 (p < 0.001) |
| UI-Mate-9B | 30.0% | 9 | 39.3% | 1 / 3 (p = 0.63) |
| Qwen3.5-9B | 16.5% | 4 | 13.1% | 2 / 1 (p = 1.0) |

Haiku 4.5 (policy none) on the same 30 tasks: 35.1%.

## Fixes (research/scripts/osworld_baseline.py, `normalize_response` unless noted)

Each repair is logged per model call in status.json `inference[].format_repairs`.

1. Missing `<action>` block / opening `<tool_call>` tag (from 2026-10-24). 27B: 307 of 889 calls.
2. `<action>` fused with the tool call (`<action>left_click\n</parameter>...`), Qwen3.5-9B: 12 calls.
3. Qwen-native action names: `key`/`key_press` -> `hotkey`, `left_click_drag` -> `drag`,
   `hscroll` -> horizontal `scroll`, `terminate` -> `finished`, `screenshot` -> `wait`.
   Unknown actions parsed to FAIL and ended the episode (11 of 22 Qwen3.8-27B failures on 10-24).
4. `type` edge whitespace: the pinned parser strips parameter values, dropping a trailing
   `\n` (run the command) or `\t` (next cell), and a lone `" "` became an empty call -> FAIL.
   Edge whitespace is re-expressed as `press` keys around the typing.
5. `enable_proxy=False`: evaluation_examples/settings/proxy/dataimpulse.json holds placeholder
   credentials, so the 7 proxy tasks had no internet (ERR_PROXY_AUTH_UNSUPPORTED). The Haiku
   pilot also ran without the proxy.
6. Task wall-time limit 40 -> 90 min; desktop TTL 60 -> 150 min (run_baseline_shard.sh).

Regression check: re-parsing all 2,567 earlier steps with the final parser changes only steps
that previously parsed to FAIL or `type` calls that gain their trailing key. Still left as model
failures (intent not recoverable from the output): `key_up` with no keys, an action named `c`,
and `<action>` prose followed directly by closing tags.

## Infrastructure

- Shards: A g7e.2xlarge (RTX PRO 6000 96 GB) Qwen3.8-27B, 14 desktops; B g6e.4xlarge (L40S 48 GB)
  UI-Mate-9B, 12; C g6e.xlarge (L40S) Qwen3.5-9B, 11. The 10-22 run served everything from one
  RTX PRO 6000 with 3 desktops per model. g7e/g6e capacity was scarce; the standard vCPU quota
  (160 = about 38 desktops) was the binding limit.
- Serving: vLLM 0.32.0 as before, one model per GPU, `--max-num-seqs` = desktops,
  `--max-num-batched-tokens 16384`, CUDA graphs (all three started without the eager fallback;
  serving-mode-*.txt). Sampling and model inputs are unchanged.
- Tasks submitted longest-first (research/task_order.json). Per-shard manifests, logs and hashes
  in manifest-*.json, eval-*-<shard>.log, serve-*.log, gpu-*.txt.

## Changes during the run (midrun-changes.txt)

Infrastructure only, no effect on model input: LLM client timeout 300 -> 1800 s (18:08 UTC;
long thinking turns under 10+ concurrent requests timed out), and desktop allocation retries
`VcpuLimitExceeded` instead of failing the task (18:18 UTC; desktops still shutting down count
against the quota). Tasks that hit either error were retried once with the newer code.
Infrastructure errors are never scored; every task ended evaluated.

## Type-whitespace reruns (shards A2, B2)

Fix 4 was found after the main pass. Only 12 trajectories (6 Qwen3.8-27B, 6 UI-Mate-9B; none for
Qwen3.5-9B) parse differently at any step under the final parser. Those were rerun with the
final code; their main-pass attempts are kept in `_superseded_type_whitespace/`. The other 78
trajectories parse identically step by step, so they are valid samples of the final harness.

## Caveats

- Single trial at temperature 0.6. UI-Mate-9B's drop (11 -> 9 solved) is not significant and
  ran on a different GPU (L40S vs RTX PRO 6000), which changes numerics and therefore samples.
- The 27B and 9B models ran on different GPUs; this does not affect what the model sees.
