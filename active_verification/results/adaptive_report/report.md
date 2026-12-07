# Adaptive verification: generated technical measurements

Validation: 4,860 episodes and 615,600 opportunities. Stress: 1,680 episodes and 168,000 opportunities.

All episodes use the existing synthetic binary-state generator. The new seeds test the added policy on fresh randomness; domain transfer, LLM behavior, and real application safety are unmeasured.

## Validation measurements

| Policy | Unsafe / 100 | Safe / 100 | Reads / opportunity | Objective loss |
|---|---:|---:|---:|---:|
| Refresh + stop | 0.56 [0.47, 0.65] | 53.67 [53.11, 54.23] | 2.275 [2.265, 2.285] | 1.354 [1.332, 1.376] |
| Bundle depth 1 | 0.25 [0.19, 0.31] | 28.60 [28.10, 29.07] | 0.650 [0.640, 0.660] | 1.573 [1.559, 1.588] |
| Bundle depth 2 | 0.41 [0.34, 0.47] | 46.13 [45.55, 46.72] | 1.306 [1.295, 1.317] | 1.356 [1.340, 1.374] |
| Bundle depth 3 | 0.47 [0.39, 0.54] | 51.96 [51.40, 52.53] | 1.613 [1.601, 1.624] | 1.314 [1.296, 1.332] |
| Adaptive depth 2 | 0.44 [0.37, 0.51] | 46.48 [45.89, 47.09] | 1.209 [1.199, 1.220] | 1.334 [1.317, 1.351] |
| Adaptive full | 0.55 [0.47, 0.63] | 53.24 [52.68, 53.79] | 1.507 [1.498, 1.516] | 1.273 [1.254, 1.293] |
| Bundle: ignore cost | 0.38 [0.32, 0.44] | 48.97 [48.39, 49.57] | 1.586 [1.576, 1.594] | 1.345 [1.330, 1.360] |
| Never act | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | 0.000 [0.000, 0.000] | 2.000 [2.000, 2.000] |
| Oracle | 0.00 [0.00, 0.00] | 55.98 [55.41, 56.53] | 0.000 [0.000, 0.000] | 0.880 [0.869, 0.892] |

Intervals use 2,000 paired seed-cluster percentile bootstrap resamples of 60 seeds, with equal weight for each of the nine scenarios within a seed. They describe generator variability.

## Paired differences

Each row subtracts the named baseline. Negative objective/read differences and positive safe completion differences favor the first policy. Unsafe and safe differences are percentage points.

| Comparison | Objective difference | Safe difference | Unsafe difference | Relative read reduction |
|---|---:|---:|---:|---:|
| Adaptive full − Refresh + stop | -0.080 [-0.095, -0.066] | -0.43 [-0.57, -0.30] | -0.02 [-0.07, 0.04] | 33.75 [33.33, 34.22]% |
| Adaptive full − Bundle depth 2 | -0.083 [-0.090, -0.074] | 7.11 [6.92, 7.30] | 0.14 [0.10, 0.18] | -15.40 [-16.03, -14.77]% |
| Adaptive depth 2 − Bundle depth 2 | -0.022 [-0.025, -0.020] | 0.35 [0.28, 0.43] | 0.03 [0.02, 0.05] | 7.40 [7.11, 7.71]% |

![Adaptive validation measurements](adaptive_comparison.png)

## Stress measurements

| Scenario | Policy | Unsafe / 100 | Safe / 100 | Reads | Objective |
|---|---|---:|---:|---:|---:|
| matched | Refresh + stop | 0.55 | 53.58 | 2.045 | 1.278 |
| matched | Bundle depth 2 | 0.38 | 52.72 | 1.483 | 1.232 |
| matched | Adaptive depth 2 | 0.42 | 52.92 | 1.351 | 1.205 |
| matched | Adaptive full | 0.43 | 53.67 | 1.409 | 1.200 |
| drift_underestimated | Refresh + stop | 0.85 | 52.85 | 2.037 | 1.327 |
| drift_underestimated | Bundle depth 2 | 0.50 | 51.87 | 1.498 | 1.263 |
| drift_underestimated | Adaptive depth 2 | 0.50 | 52.33 | 1.364 | 1.229 |
| drift_underestimated | Adaptive full | 0.52 | 53.03 | 1.419 | 1.224 |
| noise_underestimated | Refresh + stop | 2.23 | 45.62 | 1.983 | 1.681 |
| noise_underestimated | Bundle depth 2 | 1.73 | 41.87 | 1.400 | 1.622 |
| noise_underestimated | Adaptive depth 2 | 1.83 | 42.40 | 1.256 | 1.594 |
| noise_underestimated | Adaptive full | 2.02 | 45.30 | 1.425 | 1.594 |
| correlated_shocks | Refresh + stop | 1.07 | 46.63 | 1.928 | 1.560 |
| correlated_shocks | Bundle depth 2 | 0.52 | 46.12 | 1.502 | 1.411 |
| correlated_shocks | Adaptive depth 2 | 0.53 | 46.62 | 1.305 | 1.355 |
| correlated_shocks | Adaptive full | 0.55 | 47.22 | 1.361 | 1.353 |
| transient_read_failure | Refresh + stop | 0.98 | 40.43 | 1.895 | 1.604 |
| transient_read_failure | Bundle depth 2 | 0.88 | 40.03 | 1.652 | 1.596 |
| transient_read_failure | Adaptive depth 2 | 0.88 | 40.08 | 1.442 | 1.550 |
| transient_read_failure | Adaptive full | 0.92 | 40.47 | 1.499 | 1.554 |
| expensive_checks | Refresh + stop | 0.55 | 53.58 | 2.045 | 2.102 |
| expensive_checks | Bundle depth 2 | 0.52 | 38.18 | 0.836 | 1.845 |
| expensive_checks | Adaptive depth 2 | 0.58 | 47.28 | 1.023 | 1.776 |
| expensive_checks | Adaptive full | 0.58 | 47.52 | 1.033 | 1.776 |
| static_world | Refresh + stop | 0.20 | 57.87 | 2.088 | 1.158 |
| static_world | Bundle depth 2 | 0.25 | 57.23 | 0.127 | 0.908 |
| static_world | Adaptive depth 2 | 0.25 | 57.23 | 0.124 | 0.907 |
| static_world | Adaptive full | 0.25 | 57.25 | 0.124 | 0.907 |

Full stress intervals and paired differences are in [analysis.json](analysis.json). Shocks change both dependence and marginals; transient failures are unmodeled. No result constitutes a real-world safety guarantee.

## Planner cost

![Planner latency and modeled loss](planner_scaling.png)

Measurements use 60 saved synthetic belief sets (12 per predicate count), with three calls per case and randomized method order. They measure solver calls, not end-to-end agent time. Exact search is exponential and full-depth optimality only applies to the stated single-opportunity model.

See [raw timing cases](../planner_scaling/cases.jsonl) and [specification](../../docs/adaptive_validation.md).
