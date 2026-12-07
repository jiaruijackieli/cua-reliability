# Constraint Closure Planning: experiment report

Simulation: p_err=0.08 (chance an action breaks a constraint it can change), p_miss=0.1 (verifier false negative), p_replan=0.05 (unplanned action inserted), period=3, trials=400, seed=0.

## E1. Closure optimality (objective / exact optimum, synthetic, 4 constraints)

| actions | planner | gain | gain_bonus | ratio | ratio_ls | % optimal (ratio_ls) | worst (ratio_ls) | ms ratio_ls | ms optimal |
|---|---|---|---|---|---|---|---|---|---|
| 6 | 1.337 | 1.011 | 1.010 | 1.003 | 1.000 | 100.0% | 1.000 | 0.05 | 0.0 |
| 8 | 1.388 | 1.017 | 1.023 | 1.005 | 1.000 | 99.0% | 1.031 | 0.06 | 0.0 |
| 10 | 1.434 | 1.034 | 1.035 | 1.008 | 1.001 | 97.0% | 1.096 | 0.10 | 0.1 |
| 12 | 1.476 | 1.051 | 1.053 | 1.008 | 1.002 | 95.0% | 1.111 | 0.15 | 0.3 |
| 14 | 1.516 | 1.087 | 1.087 | 1.009 | 1.001 | 95.0% | 1.047 | 0.20 | 0.6 |
| 16 | 1.491 | 1.111 | 1.112 | 1.010 | 1.004 | 87.0% | 1.070 | 0.28 | 1.6 |
| 18 | 1.516 | 1.136 | 1.136 | 1.011 | 1.002 | 92.0% | 1.060 | 0.37 | 3.9 |

Scenarios (sum w_c K_c):

| scenario | planner | gain | gain_bonus | ratio | ratio_ls | optimal |
|---|---|---|---|---|---|---|
| budget_email | 50 | 49 | 49 | 40 | 40 | 40 |
| report_doc | 67 | 63 | 63 | 63 | 63 | 63 |
| flight_booking | 62 | 62 | 62 | 62 | 62 | 62 |
| file_cleanup | 46 | 44 | 44 | 43 | 43 | 43 |
| pitch_deck | 81 | 65 | 64 | 64 | 64 | 64 |
| git_fix | 55 | 47 | 47 | 47 | 47 | 47 |
| office_order | 56 | 55 | 55 | 55 | 55 | 55 |
| meeting_invite | 69 | 59 | 63 | 61 | 59 | 59 |

## E2. Policy comparison

### Hand-labeled scenarios (8 tasks)

| policy | success | constraint sat. | verify calls | stale verif. | detect delay | detected | recovery actions | total actions | closure cost |
|---|---|---|---|---|---|---|---|---|---|
| none | 36.2% ±4.7 | 82.1% | 0.00 | 0.0% | 0.00 | 0.0% | 0.00 | 9.0 | 60.8 |
| end | 77.2% ±4.1 | 94.6% | 8.09 | 29.0% | 3.22 | 92.8% | 2.24 | 11.3 | 60.8 |
| periodic | 87.8% ±3.2 | 97.4% | 10.84 | 49.1% | 0.98 | 94.6% | 1.39 | 10.4 | 60.8 |
| after_change | 93.8% ±2.4 | 98.6% | 15.13 | 64.4% | 0.07 | 98.1% | 1.12 | 10.1 | 60.8 |
| closure_detect | 87.5% ±3.2 | 97.4% | 6.91 | 15.5% | 2.12 | 92.2% | 1.97 | 11.0 | 60.8 |
| llm | 68.0% ±4.6 | 92.0% | 5.50 | 25.2% | 2.13 | 71.0% | 1.48 | 10.5 | 60.8 |
| closurefirst | 88.0% ±3.2 | 97.5% | 6.97 | 16.1% | 1.94 | 91.9% | 1.92 | 10.9 | 54.1 |
| optimal | 88.8% ±3.1 | 97.7% | 7.00 | 16.4% | 1.98 | 92.5% | 1.95 | 11.0 | 54.1 |

### Synthetic (14 actions, 4 constraints, 1 intermediate irreversible action)

| policy | success | constraint sat. | verify calls | stale verif. | detect delay | detected | recovery actions | total actions | closure cost |
|---|---|---|---|---|---|---|---|---|---|
| none | 34.0% ±9.3 | 74.5% | 0.00 | 0.0% | 0.00 | 0.0% | 0.00 | 14.7 | 77.8 |
| end | 63.0% ±9.5 | 90.0% | 5.63 | 11.5% | 6.45 | 91.0% | 2.02 | 16.7 | 77.8 |
| periodic | 86.0% ±6.8 | 96.2% | 11.94 | 63.0% | 1.25 | 90.4% | 1.32 | 15.9 | 77.8 |
| after_change | 97.0% ±3.4 | 99.2% | 15.54 | 72.0% | 0.18 | 97.7% | 1.26 | 15.9 | 77.8 |
| closure_detect | 87.0% ±6.6 | 96.8% | 5.50 | 8.9% | 3.59 | 89.5% | 1.76 | 16.4 | 77.8 |
| llm | 82.0% ±7.6 | 95.0% | 15.24 | 33.8% | 3.28 | 91.8% | 1.65 | 16.3 | 77.8 |
| closurefirst | 89.0% ±6.2 | 97.2% | 5.63 | 11.7% | 2.05 | 90.9% | 1.71 | 16.3 | 55.0 |
| optimal | 91.0% ±5.6 | 97.8% | 5.74 | 12.1% | 2.20 | 93.0% | 1.78 | 16.3 | 54.9 |

### Per scenario (success / verify calls / detection delay)

| scenario | end | after_change | closure_detect | closurefirst |
|---|---|---|---|---|
| budget_email | 90.0% / 4.1 / 3.77 | 96.0% / 10.9 / 0.09 | 96.0% / 4.4 / 2.16 | 88.0% / 4.3 / 1.95 |
| report_doc | 96.0% / 12.7 / 2.62 | 96.0% / 29.3 / 0.07 | 90.0% / 11.0 / 2.59 | 86.0% / 11.1 / 2.58 |
| flight_booking | 42.0% / 9.9 / 3.85 | 94.0% / 16.6 / 0.18 | 90.0% / 8.2 / 2.51 | 90.0% / 8.2 / 2.51 |
| file_cleanup | 70.0% / 6.8 / 2.18 | 72.0% / 10.0 / 0.12 | 72.0% / 5.7 / 0.77 | 72.0% / 5.7 / 0.67 |
| pitch_deck | 84.0% / 9.0 / 4.18 | 94.0% / 20.4 / 0.11 | 86.0% / 9.4 / 2.02 | 92.0% / 9.1 / 2.15 |
| git_fix | 82.0% / 7.2 / 1.64 | 86.0% / 10.3 / 0.08 | 84.0% / 6.4 / 1.21 | 86.0% / 6.2 / 0.91 |
| office_order | 44.0% / 8.5 / 3.49 | 94.0% / 13.2 / 0.06 | 90.0% / 6.6 / 1.56 | 90.0% / 6.7 / 1.55 |
| meeting_invite | 92.0% / 6.7 / 3.81 | 88.0% / 10.5 / 0.00 | 90.0% / 6.3 / 1.82 | 80.0% / 6.4 / 1.46 |

## E3. Ablations

### Dynamic reopening (closurefirst, by replanning rate)

| p_replan | success (reopen) | success (no reopen) | stale verif. (reopen) | stale verif. (no reopen) | final violations (reopen) | final violations (no reopen) |
|---|---|---|---|---|---|---|
| 0.0 | 89.8% | 86.8% | 5.0% | 4.6% | 0.102 | 0.135 |
| 0.05 | 89.5% | 83.5% | 10.7% | 10.7% | 0.105 | 0.172 |
| 0.15 | 88.0% | 79.8% | 19.4% | 20.5% | 0.122 | 0.212 |
| 0.3 | 87.2% | 74.2% | 28.7% | 31.3% | 0.135 | 0.280 |

### Dependency-graph errors: missed D edges

| miss rate | end success | after_change success | closure_detect success | closurefirst success | end verifications | after_change verifications | closure_detect verifications | closurefirst verifications |
|---|---|---|---|---|---|---|---|---|
| 0.0 | 71.0% | 97.5% | 90.0% | 89.5% | 5.42 | 15.02 | 5.38 | 5.54 |
| 0.1 | 70.8% | 95.0% | 86.5% | 85.5% | 5.40 | 13.71 | 5.33 | 5.53 |
| 0.2 | 70.0% | 88.0% | 81.5% | 80.5% | 5.33 | 12.34 | 5.30 | 5.52 |
| 0.3 | 70.0% | 85.0% | 78.8% | 72.0% | 5.30 | 10.99 | 5.28 | 5.41 |
| 0.4 | 70.0% | 79.5% | 74.5% | 66.8% | 5.26 | 9.79 | 5.20 | 5.31 |

### Dependency-graph errors: spurious D edges

| spurious rate | end success | after_change success | closure_detect success | closurefirst success | end verifications | after_change verifications | closure_detect verifications | closurefirst verifications | end detection_delay | after_change detection_delay | closure_detect detection_delay | closurefirst detection_delay |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.0 | 71.0% | 97.5% | 90.0% | 89.5% | 5.42 | 15.02 | 5.38 | 5.54 | 6.52 | 0.24 | 3.76 | 1.92 |
| 0.1 | 71.2% | 98.2% | 90.5% | 88.5% | 5.67 | 18.67 | 5.51 | 5.73 | 6.56 | 0.20 | 4.31 | 2.71 |
| 0.2 | 71.5% | 98.5% | 91.0% | 90.5% | 5.95 | 22.58 | 5.69 | 5.96 | 6.63 | 0.19 | 4.75 | 3.20 |
| 0.3 | 72.0% | 98.8% | 91.5% | 90.0% | 6.14 | 26.45 | 5.81 | 6.07 | 6.64 | 0.18 | 5.08 | 3.82 |
| 0.4 | 72.2% | 99.0% | 91.2% | 93.8% | 6.36 | 30.22 | 5.91 | 6.16 | 6.66 | 0.16 | 5.50 | 4.21 |

### Task length (4 constraints)

| actions | periodic success | end success | after_change success | closure_detect success | closurefirst success | periodic detection_delay | end detection_delay | after_change detection_delay | closure_detect detection_delay | closurefirst detection_delay | periodic recovery | end recovery | after_change recovery | closure_detect recovery | closurefirst recovery | periodic verifications | end verifications | after_change verifications | closure_detect verifications | closurefirst verifications |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 8 | 92.0% | 83.0% | 94.0% | 91.5% | 91.5% | 1.04 | 3.10 | 0.07 | 1.12 | 0.70 | 0.76 | 0.81 | 0.63 | 0.59 | 0.73 | 6.81 | 4.92 | 8.02 | 4.69 | 4.87 |
| 16 | 91.5% | 68.5% | 93.5% | 86.5% | 90.0% | 1.23 | 7.46 | 0.35 | 5.13 | 2.59 | 1.68 | 2.54 | 1.45 | 1.95 | 2.18 | 13.96 | 5.83 | 17.95 | 5.57 | 5.93 |
| 32 | 89.0% | 39.0% | 95.5% | 78.0% | 79.0% | 1.56 | 15.58 | 0.37 | 13.57 | 7.67 | 3.80 | 6.46 | 3.15 | 5.85 | 5.79 | 28.70 | 7.41 | 37.21 | 7.26 | 7.75 |
| 64 | 85.5% | 22.0% | 96.5% | 74.0% | 77.0% | 1.53 | 33.02 | 0.40 | 30.87 | 21.25 | 7.05 | 15.82 | 6.52 | 14.31 | 16.45 | 57.05 | 9.44 | 75.81 | 9.59 | 11.62 |

### Number of constraints (24 actions)

| constraints | periodic success | end success | after_change success | closure_detect success | closurefirst success | periodic detection_delay | end detection_delay | after_change detection_delay | closure_detect detection_delay | closurefirst detection_delay | periodic recovery | end recovery | after_change recovery | closure_detect recovery | closurefirst recovery | periodic verifications | end verifications | after_change verifications | closure_detect verifications | closurefirst verifications |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 93.0% | 34.0% | 99.0% | 88.0% | 85.0% | 1.44 | 12.04 | 0.22 | 10.72 | 9.41 | 2.66 | 3.81 | 2.46 | 4.05 | 4.54 | 15.78 | 3.80 | 27.36 | 3.93 | 4.25 |
| 4 | 92.5% | 59.0% | 96.0% | 85.0% | 84.0% | 1.41 | 11.64 | 0.35 | 8.56 | 5.09 | 2.60 | 4.34 | 2.25 | 3.78 | 3.84 | 20.96 | 6.43 | 27.35 | 6.41 | 6.81 |
| 8 | 91.5% | 62.0% | 94.5% | 82.0% | 82.0% | 1.56 | 11.24 | 0.47 | 6.10 | 2.75 | 2.56 | 3.62 | 2.17 | 2.91 | 2.93 | 24.75 | 11.03 | 27.58 | 10.64 | 10.88 |
| 12 | 85.5% | 73.0% | 88.0% | 82.5% | 79.0% | 1.43 | 10.75 | 0.28 | 4.76 | 1.82 | 2.43 | 3.58 | 2.35 | 2.85 | 2.79 | 26.63 | 15.48 | 28.98 | 15.08 | 15.25 |

### Intermediate irreversible actions (24 actions, 4 constraints)

| irreversible | periodic success | end success | after_change success | closure_detect success | closurefirst success | periodic final_violations | end final_violations | after_change final_violations | closure_detect final_violations | closurefirst final_violations | periodic verifications | end verifications | after_change verifications | closure_detect verifications | closurefirst verifications |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 96.5% | 86.5% | 96.5% | 85.0% | 88.5% | 0.04 | 0.14 | 0.04 | 0.17 | 0.12 | 21.31 | 6.63 | 28.13 | 6.57 | 7.46 |
| 1 | 92.5% | 59.0% | 96.0% | 85.0% | 84.0% | 0.07 | 0.47 | 0.04 | 0.17 | 0.17 | 20.96 | 6.43 | 27.35 | 6.41 | 6.81 |
| 2 | 88.5% | 34.5% | 93.5% | 83.0% | 85.5% | 0.12 | 0.92 | 0.07 | 0.17 | 0.15 | 20.02 | 6.32 | 25.66 | 6.21 | 6.54 |
| 3 | 85.5% | 23.5% | 94.0% | 82.0% | 90.5% | 0.17 | 1.22 | 0.07 | 0.20 | 0.10 | 19.43 | 6.29 | 24.67 | 6.19 | 6.47 |

### ClosureFirst scoring rule (synthetic, simulated)

| rule | success | detect delay | recovery | closure cost |
|---|---|---|---|---|
| gain | 92.0% | 2.46 | 1.80 | 58.4 |
| gain_bonus | 92.0% | 2.44 | 1.78 | 58.4 |
| ratio | 89.2% | 2.06 | 1.62 | 54.5 |
| ratio_ls | 89.5% | 1.92 | 1.65 | 54.1 |

## E4. Cost-matched comparison, hybrids and sensitivity

Hybrid variants: `+checksN` checks N times at the closure point; `+progN` adds a progress check every N writers of a still-open constraint (a pass does not verify it). `periodic+kN` verifies every N actions.

### Success vs. verify calls (Pareto)

![pareto](pareto.png)

**scenarios**

| policy | verify calls | success | on frontier | periodic at same calls | Δ vs periodic |
|---|---|---|---|---|---|
| closure_detect | 6.91 | 87.5% ±3.2 | yes | - | - |
| closurefirst | 6.97 | 88.0% ±3.2 | yes | - | - |
| closurefirst+prog4 | 7.70 | 91.5% ±2.7 | yes | - | - |
| end | 8.09 | 77.2% ±4.1 |  | - | - |
| periodic+k12 | 8.24 | 77.2% ±4.1 |  | - | - |
| periodic+k8 | 8.29 | 79.0% ±4.0 |  | - | - |
| periodic+k6 | 8.67 | 83.5% ±3.6 |  | - | - |
| periodic+k4 | 9.48 | 88.5% ±3.1 |  | - | - |
| closurefirst+prog2 | 9.95 | 93.8% ±2.4 | yes | 88.2% | +5.5 |
| periodic+k3 | 10.84 | 87.8% ±3.2 |  | - | - |
| periodic+k2 | 12.38 | 91.2% ±2.8 |  | - | - |
| closurefirst+checks2 | 13.36 | 96.8% ±1.7 | yes | 92.1% | +4.6 |
| closurefirst+prog4+checks2 | 13.77 | 97.0% ±1.7 | yes | 92.5% | +4.5 |
| after_change | 15.13 | 93.8% ±2.4 |  | 93.8% | +0.0 |
| periodic+k1 | 15.13 | 93.8% ±2.4 |  | - | - |
| closurefirst+prog2+checks2 | 15.75 | 97.5% ±1.5 | yes | - | - |
| closurefirst+checks3 | 19.44 | 97.2% ±1.6 |  | - | - |

**synthetic14**

| policy | verify calls | success | on frontier | periodic at same calls | Δ vs periodic |
|---|---|---|---|---|---|
| closure_detect | 5.38 | 90.0% ±2.9 | yes | - | - |
| end | 5.42 | 71.0% ±4.5 |  | - | - |
| closurefirst | 5.54 | 89.5% ±3.0 |  | - | - |
| closurefirst+prog4 | 5.98 | 91.2% ±2.8 | yes | - | - |
| periodic+k12 | 6.12 | 79.2% ±4.0 |  | - | - |
| periodic+k8 | 7.79 | 80.5% ±3.9 |  | - | - |
| periodic+k6 | 9.01 | 85.0% ±3.5 |  | - | - |
| closurefirst+prog2 | 9.27 | 92.5% ±2.6 | yes | 85.5% | +7.0 |
| closurefirst+checks2 | 10.28 | 98.5% ±1.2 | yes | 87.5% | +11.0 |
| closurefirst+prog4+checks2 | 10.64 | 98.8% ±1.1 | yes | 88.3% | +10.5 |
| periodic+k4 | 10.75 | 88.5% ±3.1 |  | - | - |
| periodic+k3 | 11.74 | 92.0% ±2.7 |  | - | - |
| periodic+k2 | 13.21 | 92.8% ±2.5 |  | - | - |
| closurefirst+prog2+checks2 | 13.82 | 99.0% ±1.0 | yes | 94.4% | +4.6 |
| closurefirst+checks3 | 14.83 | 100.0% ±0.0 | yes | 97.0% | +3.0 |
| after_change | 15.02 | 97.5% ±1.5 |  | 97.5% | +0.0 |
| periodic+k1 | 15.02 | 97.5% ±1.5 |  | - | - |

**synthetic32**

| policy | verify calls | success | on frontier | periodic at same calls | Δ vs periodic |
|---|---|---|---|---|---|
| closure_detect | 7.26 | 78.0% ±5.8 | yes | - | - |
| end | 7.41 | 39.0% ±6.8 |  | - | - |
| closurefirst | 7.75 | 79.0% ±5.7 | yes | - | - |
| closurefirst+prog4 | 12.67 | 94.0% ±3.3 | yes | - | - |
| periodic+k12 | 13.45 | 78.5% ±5.7 |  | - | - |
| closurefirst+checks2 | 13.93 | 99.0% ±1.4 | yes | 79.0% | +20.0 |
| periodic+k8 | 17.66 | 83.0% ±5.2 |  | - | - |
| closurefirst+prog4+checks2 | 17.95 | 99.0% ±1.4 |  | 83.3% | +15.7 |
| closurefirst+checks3 | 19.45 | 100.0% ±0.0 | yes | 84.8% | +15.2 |
| periodic+k6 | 20.70 | 86.0% ±4.8 |  | - | - |
| closurefirst+prog2 | 20.84 | 94.5% ±3.2 |  | 86.0% | +8.5 |
| periodic+k4 | 25.32 | 87.0% ±4.7 |  | - | - |
| closurefirst+prog2+checks2 | 25.87 | 100.0% ±0.0 |  | 87.3% | +12.7 |
| periodic+k3 | 28.70 | 89.0% ±4.3 |  | - | - |
| periodic+k2 | 32.36 | 94.0% ±3.3 |  | - | - |
| after_change | 37.21 | 95.5% ±2.9 |  | 95.5% | +0.0 |
| periodic+k1 | 37.21 | 95.5% ±2.9 |  | - | - |

### Where reordering pays: closurefirst − closure_detect (paired, synthetic, 4 constraints)

| actions | irreversible | Δ success (95% CI) | success CF / CD | detect delay CF / CD | recovery CF / CD | closure cost CF / CD |
|---|---|---|---|---|---|---|
| 14 | 0 | -0.5 ±4.2 | 87.8% / 88.2% | 2.36 / 3.93 | 1.95 / 1.84 | 57.3 / 81.9 |
| 14 | 1 | -0.5 ±3.7 | 89.5% / 90.0% | 1.92 / 3.76 | 1.65 / 1.58 | 54.1 / 78.8 |
| 14 | 2 | -3.5 ±3.7 | 88.0% / 91.5% | 1.82 / 3.37 | 1.53 / 1.61 | 48.8 / 72.8 |
| 14 | 3 | +1.2 ±4.0 | 91.0% / 89.8% | 1.66 / 3.10 | 1.26 / 1.30 | 43.9 / 66.5 |
| 14 | 4 | +0.5 ±3.3 | 90.0% / 89.5% | 1.17 / 2.45 | 1.17 / 1.12 | 38.1 / 59.3 |
| 24 | 0 | +3.8 ±4.9 | 86.2% / 82.5% | 5.27 / 9.18 | 4.29 / 4.04 | 108.1 / 156.9 |
| 24 | 1 | -0.8 ±5.1 | 82.8% / 83.5% | 5.19 / 8.84 | 3.83 / 3.80 | 101.9 / 149.4 |
| 24 | 2 | +3.2 ±4.9 | 84.5% / 81.2% | 4.79 / 8.45 | 3.48 / 3.41 | 100.0 / 147.5 |
| 24 | 3 | +3.2 ±4.4 | 88.2% / 85.0% | 4.03 / 8.42 | 3.18 / 3.35 | 93.9 / 141.6 |
| 24 | 4 | +2.5 ±5.0 | 84.8% / 82.2% | 4.12 / 8.10 | 3.18 / 3.38 | 88.5 / 135.8 |
| 40 | 0 | +0.8 ±5.5 | 79.8% / 79.0% | 11.30 / 18.65 | 8.06 / 8.60 | 200.3 / 285.2 |
| 40 | 1 | -0.8 ±5.7 | 78.0% / 78.8% | 10.89 / 17.00 | 7.52 / 8.00 | 194.4 / 281.7 |
| 40 | 2 | +4.8 ±5.3 | 82.5% / 77.8% | 10.58 / 16.94 | 8.01 / 7.40 | 185.8 / 270.7 |
| 40 | 3 | +4.0 ±5.1 | 81.8% / 77.8% | 10.20 / 17.30 | 7.16 / 7.40 | 181.5 / 267.7 |
| 40 | 4 | +0.0 ±5.3 | 80.0% / 80.0% | 9.43 / 16.09 | 7.37 / 7.03 | 178.1 / 263.5 |

### Long tasks with hybrids (4 constraints)

| actions | periodic success | after_change success | closurefirst success | closurefirst+checks2 success | closurefirst+prog4 success | closurefirst+prog4+checks2 success | closurefirst+prog2+checks2 success | periodic verifications | after_change verifications | closurefirst verifications | closurefirst+checks2 verifications | closurefirst+prog4 verifications | closurefirst+prog4+checks2 verifications | closurefirst+prog2+checks2 verifications |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 8 | 92.0% | 94.0% | 91.5% | 98.5% | 91.5% | 98.5% | 98.5% | 6.81 | 8.02 | 4.87 | 9.29 | 4.88 | 9.30 | 9.90 |
| 16 | 91.5% | 93.5% | 90.0% | 99.0% | 92.0% | 99.0% | 99.5% | 13.96 | 17.95 | 5.93 | 10.82 | 6.86 | 11.66 | 15.15 |
| 32 | 89.0% | 95.5% | 79.0% | 99.0% | 94.0% | 99.0% | 100.0% | 28.70 | 37.21 | 7.75 | 13.93 | 12.67 | 17.95 | 25.87 |
| 64 | 85.5% | 96.5% | 77.0% | 97.5% | 93.0% | 99.0% | 99.5% | 57.05 | 75.81 | 11.62 | 20.23 | 23.42 | 29.48 | 46.69 |

### Sensitivity to p_err / p_miss (synthetic, 14 actions): success (verify calls)

| p_err / p_miss | periodic | after_change | closure_detect | closurefirst | closurefirst+prog4+checks2 |
|---|---|---|---|---|---|
| 0.03/0.0 | 98.5% (11.0) | 100.0% (14.1) | 100.0% (4.7) | 100.0% (4.8) | 100.0% (9.5) |
| 0.03/0.1 | 96.5% (11.0) | 98.2% (14.1) | 95.2% (4.6) | 95.0% (4.7) | 99.5% (9.5) |
| 0.03/0.25 | 93.0% (11.0) | 95.8% (14.1) | 91.0% (4.6) | 87.5% (4.6) | 97.8% (9.5) |
| 0.08/0.0 | 96.5% (11.8) | 100.0% (15.0) | 100.0% (5.6) | 100.0% (5.7) | 100.0% (10.6) |
| 0.08/0.1 | 92.0% (11.7) | 97.5% (15.0) | 90.0% (5.4) | 89.5% (5.5) | 98.8% (10.6) |
| 0.08/0.25 | 81.5% (11.6) | 90.0% (15.0) | 78.2% (5.2) | 74.8% (5.3) | 94.2% (10.7) |
| 0.15/0.0 | 93.2% (13.2) | 100.0% (16.7) | 100.0% (7.0) | 100.0% (7.2) | 100.0% (12.4) |
| 0.15/0.1 | 87.8% (13.2) | 95.0% (16.7) | 82.0% (6.6) | 82.0% (6.8) | 98.5% (12.6) |
| 0.15/0.25 | 71.2% (12.9) | 79.0% (16.5) | 62.7% (6.1) | 59.8% (6.4) | 92.5% (12.7) |

### Correlated verifier misses (p_miss = 0.2; miss_corr = chance a re-check repeats the first outcome)

| miss_corr | periodic success | after_change success | closurefirst success | closurefirst+checks2 success | closurefirst+prog4+checks2 success | periodic verifications | after_change verifications | closurefirst verifications | closurefirst+checks2 verifications | closurefirst+prog4+checks2 verifications |
|---|---|---|---|---|---|---|---|---|---|---|
| 0.0 | 85.8% | 93.2% | 79.5% | 96.8% | 96.8% | 11.66 | 14.98 | 5.42 | 10.33 | 10.70 |
| 0.5 | 81.5% | 89.5% | 78.2% | 86.0% | 88.8% | 11.55 | 14.93 | 5.38 | 10.03 | 10.51 |
| 0.9 | 79.8% | 82.0% | 76.8% | 78.0% | 79.0% | 11.52 | 14.68 | 5.34 | 9.73 | 10.17 |
