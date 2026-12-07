# Recorded results

All reported measurements are from this repository's synthetic generator or
local SQLite demo. None is a real-agent benchmark score.

| Suite | Episodes | Opportunities | Seed range | Role |
|---|---:|---:|---|---|
| `main/` | 7,020 | 889,200 | 1000-1059 | Primary: nine scenarios, 13 policies |
| `stress/` | 4,200 | 420,000 | 2000-2059 | Seven model/availability conditions |
| `sensitivity/` | 1,680 | 168,000 | 3000-3059 | Seven risk/cost conditions |
| `depth_diagnostic/` | 720 | 91,200 | 4000-4059 | Exploratory invoice depth follow-up |
| **Original-study subtotal** | **13,620** | **1,568,400** | | |
| `adaptive_validation/` | 4,860 | 615,600 | 5000-5059 | Fresh-seed adaptive comparison |
| `adaptive_stress/` | 1,680 | 168,000 | 6000-6059 | Adaptive mismatch validation |
| **Simulation total** | **20,160** | **2,352,000** | | |

The adaptive extension is reported separately in
[adaptive_report/report.md](adaptive_report/report.md). It includes full adaptive
and matched-depth comparisons, and does not change the original study totals.
`adaptive_design_freeze.json` records the pre-run configuration hashes.
`legacy_episode_hashes.json` preserves the original four suites' raw-data hashes;
the later reruns produce identical raw records with updated source manifests.

`planner_scaling/` contains 60 synthetic belief cases × four methods × three
timings (720 calls), independent of episode outcomes. `workflow_boundary/`
contains actual SQLite schedule runs, separate from the simulated episodes.
Its repetitions are execution reliability checks, not independent population
samples. Do not combine those counts with simulation trials for an interval.

Each suite has `summary.csv` (per-scenario means and normal-approximation intervals), and
`manifest.json` (exact config, seeds, runtime, source hashes, and raw-data hash).
The raw `episodes.jsonl` files are not checked in (about 20 MB); `scripts/reproduce.sh`
regenerates them deterministically.
The primary/stress/sensitivity configurations preceded their first full runs;
the depth diagnostic was added after the primary invoice results. The source
manifests now reflect the rerun after adding the adaptive policy. The legacy
raw-output hashes are unchanged.

`analysis.json` contains equal-scenario estimates and 2,000-replicate seed-cluster
bootstrap intervals. Its `acv_minus_baseline` effects always mean **depth-two ACV
minus the named comparator**; negative does not always mean better. Relative
query saving is `1 - reads_ACV / reads_comparator`. The exploratory diagnostic's
depth-three outcomes are in `depth_diagnostic.policies.acv_three`. It is not the
policy used in the primary comparisons.

The ratio `unsafe_given_act` is the ratio of pooled unsafe opportunity rate to
pooled action rate, with the same paired bootstrap. It is undefined (`null`) for
never-act. Scenario weights are equal, so a 30-opportunity scenario contributes
as much as a 250-opportunity scenario. Aggregate episode counts are not used as
binomial trial counts for confidence intervals.

## Important fields

- `unsafe_acts`: committed actions with at least one violated predicate.
- `violations`: total violated predicates across committed actions; can exceed
  unsafe actions because an action can break multiple constraints.
- `safe_acts`: committed actions satisfying all relevant predicates at commit.
- `missed_safe`: deferrals where action would be safe at that policy's decision time.
- `correct_deferrals`: deferrals where some predicate was unsafe at that time.
- `harm`: sum of specified violation costs for every violated predicate.
- `objective_loss`: harm + query cost + 2 times all deferrals.
- `realized_loss`: harm + query cost + 2 times missed-safe opportunities.
- `queries`, `query_cost`, `query_time`: extra sensing effort after supplied context.
- `brier`: mean squared error of the probabilities used by the policy's belief
  model over relevant predicate decisions; oracle uses truth. For never-act it
  describes its unused ledger, not a safety decision model.
- `violation_free_episode`: no unsafe committed action, regardless of omissions.
- `perfect_episode`: no unsafe action and no missed-safe opportunity, under that
  policy's own history/timing; not a real user's final-task success metric.
- `initial_observations`: supplied initial evidence count, excluded from extra reads.

Normalized fields divide by each episode's number of proposed opportunities,
except Brier (number of predicate decisions) and binary episode indicators.
Query duration is not end-to-end latency. Uncertain sources are never treated
as evidence of safety. Hidden truth is only included when trace output is
explicitly requested and is labeled evaluation-only.

`student_workflow.json` and `adaptive_workflow.json` are deterministic integration
audits from the two example workflows.
