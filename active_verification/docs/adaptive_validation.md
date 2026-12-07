# Adaptive solver: technical validation specification

## Question and scope

The original ACV evaluates ordered, fixed bundles. A cheaper implementation of
the same decision objective may stop after an adverse read or select the next
read based on its result. The new implementation is an **established Bellman
recurrence**, used as an exact reference for a restricted problem. It is not
claimed as a new algorithm or a globally optimal agent policy.

For current marginal belief vector b, available reads S, and depth h:

```text
V_0(b,S) = g(b)
V_h(b,S) = min(g(b), min over i in S:
    c_i + sum_y P(y | advance(b, latency_i))
                    V_(h-1)(update(advance(b, latency_i), i, y), S\{i}))
```

`g` is the existing minimum admissible act/defer loss. Every fact ages during
every read; action delay is included when computing `g`. Query costs inside a
branch are incurred only on that branch. Reads have two possible observations;
an unavailable read is an unmodeled event in the stress study. Only the first
query is returned, and execution replans after its actual observation.

Full depth uses h=|S|. Backward induction proves minimal **modeled expected loss**
among trees with no repeated read and no waiting-only action during this single
opportunity: leaves exhaust legal terminal actions and each internal minimization
exhausts remaining first reads and their optimal continuations. The tree set
includes every fixed bundle, so its modeled root value cannot exceed the best
bundle's value. Floating-point comparisons allow a small machine-scale tolerance.
These statements do not imply empirical superiority under model mismatch,
correct risk calibration, or optimal behavior across repeated opportunities.

`acv_adaptive_two` limits each planning call to depth two. Like the prior bundle
policy, it replans with a renewed lookahead limit; both can read more than twice
over one opportunity, but neither rereads a predicate. This is a receding
lookahead comparison, not a two-read total execution budget. The full solver
rejects more than eight available predicates because its search is exponential.

## Fixed evaluation choices

Before the full runs, `results/adaptive_design_freeze.json` recorded hashes of
both configurations, comparisons, and the primary endpoint. This is a local
timestamped record, not public preregistration. All these tests were motivated
by the already-inspected original study. Fresh seeds test implementation behavior
under the same generator; they do not create new domains or external validity.

- Validation: 60 seed clusters (5000–5059), original nine scenarios, nine policies;
  4,860 episodes. Include bundle depths 1/2/3, adaptive depth 2/full, refresh with
  short-circuiting, cost-free-planning ablation, never-act, and hidden-state oracle.
- Stress: 60 clusters (6000–6059), original seven stress scenarios, four policies;
  1,680 episodes. Include refresh, bundle depth 2, adaptive depth 2/full.
- Primary endpoint: objective loss per opportunity for adaptive-full versus
  refresh and bundle-2, and adaptive-2 versus bundle-2. Report all comparisons,
  regardless of direction, with paired seed-cluster 95% percentile bootstrap
  intervals (2,000 replicates). No significance or noninferiority claim.
- Secondary endpoints: unsafe actions, safe completion, queries, task-oriented
  loss, Brier score, and violation-free episodes. Pair policies by exogenous seed;
  endogenous action histories and commit times differ.
- Independent code checks: enumerate all 74 legal two-predicate action/read
  trees directly over hidden-state/sensor worlds, without the planner's Bayesian
  helpers; compare optimum value with the new implementation. Test aging,
  delay, complementarity, exclusions, and one-step equivalence separately.
- Scaling: 60 synthetic belief sets across 2–6 predicates, four planners, three
  timed calls per case. Save every specification and time. Compare model values
  and measured CPU latency separately; runtime is not in the policy objective.

The existing primary/stress/sensitivity/depth suites are also rerun after the
source change. Their raw-record hashes must equal the hashes captured before the
change. This checks that introducing the new policy does not alter old results.

## Reproduce

```bash
python3 -m unittest discover -s tests -v
python3 -m acv.experiment --config configs/adaptive_validation.json --output results/adaptive_validation --workers 4
python3 -m acv.experiment --config configs/adaptive_stress.json --output results/adaptive_stress --workers 4
python3 scripts/benchmark_planners.py
.venv/bin/python scripts/analyze_adaptive.py
python3 scripts/verify_results.py
```

The actual SQLite boundary benchmark is a separate engineering validation. It
tests atomic execution and idempotency, not the adaptive sensing algorithm.
Neither benchmark tests natural-language extraction, a GUI agent, external
services, real users, or learned probability calibration.
