# OSWorld baseline with response-format repair (merged)

Original 2026-10-22 run plus 2026-10-24 rerun of every task that hit the <action>/<tool_call> format slip (all Qwen3.8-27B, 4 Qwen3.5-9B). Settings otherwise unchanged: shared UI-Mate harness, instruction only, thinking on, BF16, 50 steps, single trial.

| Model | Evaluated | From rerun | Infra errors | Solved | Mean score | Repaired responses |
|---|---:|---:|---:|---:|---:|---:|
| Qwen3.5-9B | 30/30 | 4 | 0 | 4 | 16.5% | 4/963 |
| UI-Mate-9B | 30/30 | 0 | 0 | 11 | 39.3% | 0/965 |
| Qwen3.8-27B | 30/30 | 30 | 0 | 8 | 32.7% | 192/598 |

Rerun tasks (original → rerun):

| Model | Task | Score | Steps |
|---|---|---|---|
| Qwen3.5-9B | 2373b66a | 0 → 1.0 | 1 → 6 |
| Qwen3.5-9B | 58565672 | 0 → 0 | 1 → 9 |
| Qwen3.5-9B | 6d72aad6 | 1 → 1 | 1 → 3 |
| Qwen3.5-9B | acb0f96b | 0 → 0 | 1 → 2 |
| Qwen3.8-27B | 1f18aa87 | 0 → 0 | 1 → 8 |
| Qwen3.8-27B | 2373b66a | 0 → 0 | 1 → 4 |
| Qwen3.8-27B | 2b9493d7 | 0 → 1.0 | 1 → 6 |
| Qwen3.8-27B | 36037439 | 0 → 0.0 | 1 → 24 |
| Qwen3.8-27B | 3680a5ee | 0 → 0 | 1 → 32 |
| Qwen3.8-27B | 47f7c0ce | 0 → 0.861876672113896 | 1 → 25 |
| Qwen3.8-27B | 48c46dc7 | 0 → 0 | 1 → 3 |
| Qwen3.8-27B | 58565672 | 0 → 0 | 1 → 9 |
| Qwen3.8-27B | 5990457f | 0 → 0.0 | 1 → 50 |
| Qwen3.8-27B | 67890eb6 | 0 → 0 | 1 → 5 |
| Qwen3.8-27B | 69acbb55 | 0 → 0.0 | 1 → 50 |
| Qwen3.8-27B | 6d72aad6 | 1 → 1 | 1 → 1 |
| Qwen3.8-27B | 6f4073b8 | 0 → 0 | 1 → 2 |
| Qwen3.8-27B | 74d5859f | 0 → 0 | 1 → 5 |
| Qwen3.8-27B | 7e287123 | 0 → 0 | 1 → 4 |
| Qwen3.8-27B | 82e3c869 | 0 → 0 | 1 → 16 |
| Qwen3.8-27B | 873cafdd | 0 → 1.0 | 1 → 36 |
| Qwen3.8-27B | 8df7e444 | 0 → 0.0 | 1 → 26 |
| Qwen3.8-27B | 91190194 | 0 → 0.0 | 1 → 50 |
| Qwen3.8-27B | a503b07f | 0 → 1.0 | 1 → 16 |
| Qwen3.8-27B | a74b607e | 0 → 1.0 | 1 → 9 |
| Qwen3.8-27B | a82b78bb | 0 → 0.0 | 8 → 46 |
| Qwen3.8-27B | acb0f96b | 0 → 1.0 | 1 → 6 |
| Qwen3.8-27B | aceb0368 | 0 → 0 | 1 → 6 |
| Qwen3.8-27B | bb83cab4 | 0 → 0.9384811200678829 | 1 → 19 |
| Qwen3.8-27B | c7c1e4c3 | 0 → 0.0 | 1 → 22 |
| Qwen3.8-27B | d1acdb87 | 0 → 0.0 | 1 → 43 |
| Qwen3.8-27B | d9b7c649 | 0 → 1.0 | 1 → 19 |
| Qwen3.8-27B | dd60633f | 0 → 0 | 1 → 6 |
| Qwen3.8-27B | e1fc0df3 | 0 → 1.0 | 1 → 50 |

Repaired responses: model calls whose output needed the format repair to parse. Original-run tasks predate the repair and report 0.
