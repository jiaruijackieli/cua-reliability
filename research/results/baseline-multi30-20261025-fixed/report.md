# OSWorld baseline: previous 30 multi_apps tasks

Shared GUI prompt with an XML syntax example and UI-Mate parser; instruction only, thinking on, BF16, 50 steps, three environments per model. Two 9B models share the GPU concurrently; 27B follows. No closure policies or task demonstrations. Single trial per task.

| Model | Evaluated | Infra errors | Pending/running | Mean score (evaluated) |
|---|---:|---:|---:|---:|
| Qwen3.5-9B | 30/30 | 0 | 0 | 16.5% |
| UI-Mate-9B | 30/30 | 0 | 0 | 30.0% |
| Qwen3.8-27B | 30/30 | 0 | 0 | 59.6% |

Incomplete runs have no full-set score. Infrastructure errors are not scored as model failures.
