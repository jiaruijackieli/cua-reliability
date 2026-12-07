# Active constraint verification (ACV)

Before an agent takes an action, some facts have to still be true: the student
hasn't submitted yet, the invoice is still unpaid, nobody approved an extension
in the meantime. Re-reading every fact before every action is slow. Trusting what
you read five minutes ago is how you send the wrong email. ACV sits in between:
it keeps a time-stamped belief for each fact, models how fast that belief goes
stale, and only pays for a re-check when the check is worth more than it costs.

This part of the repo is a synthetic study plus a small local integration. It is
not run against a real computer-use benchmark yet.

## How it works

1. Bind each proposed action to the entity-scoped constraints it depends on.
2. Keep a probability, timestamp and provenance for each constraint, separate from the requirement itself.
3. Age that evidence with an explicit drift model, so a fact checked a minute ago is not treated as certain.
4. Compare act / defer / verify-a-bundle by expected loss.
5. Buy a check only when its decision value beats its cost.
6. Hand an accepted action to a separate execution boundary (a SQLite outbox here), which does the actual commit.

```python
from acv import ConstraintSpec, EvidenceLedger, choose_acv

spec = ConstraintSpec(
    key="student-17:extension", source="extensions",
    violation_cost=20, prior_unsafe=.10, stationary_unsafe=.15,
    drift_rate=.005, observation_error=.02,
    query_cost=.20, query_latency=1,
)
ledger = EvidenceLedger([spec])
ledger.observe(spec.key, observed_unsafe=False, now=0, provenance="extension record v1")
decision = choose_acv([spec], ledger, now=100, defer_cost=2,
                      risk_limit=.10, max_bundle_size=2)
print(decision)  # verify, act or defer; it never executes anything itself
```

Query value here is decision improvement, not entropy reduction. The main policy
looks at ordered bundles of up to two checks; `acv/adaptive.py` adds an exact
adaptive planner that picks the next check after seeing the previous answer.

## Results

Primary suite: 7,020 synthetic episodes (9 scenarios, 60 matched seeds, 13 policies).
Full table with bootstrap intervals in [results/primary_table.md](results/primary_table.md).

| Policy | Unsafe / 100 | Safe completed / 100 | Reads / opportunity | Objective loss |
|---|---:|---:|---:|---:|
| Verify all | 0.70 | 53.5 | 3.33 | 1.54 |
| Refresh + stop early | 0.70 | 53.5 | 2.27 | 1.38 |
| ACV, depth 2 | 0.50 | 45.8 | 1.30 | 1.38 |
| ACV, no evidence aging | 11.01 | 47.7 | 0.18 | 2.80 |
| Oracle | 0.00 | 55.8 | 0.00 | 0.88 |

- Depth-2 ACV reads about 43% fewer facts than the strongest refresh baseline and
  makes fewer unsafe actions, but it also completes fewer safe ones. Objective
  loss is basically tied. It's a cost/completion tradeoff, not a strict win.
- Turning off evidence aging is a disaster (11 unsafe per 100), which is the
  point: stale reads are the failure mode.
- The adaptive planner, on 4,860 fresh-seed episodes, used 33.75% fewer reads
  than refresh-with-short-circuit, with objective loss 1.273 vs 1.354. The
  unsafe-action difference interval includes zero.
- Exact adaptive search is exponential: median planning time goes from 2.46 ms
  at four predicates to 384 ms at six ([adaptive report](results/adaptive_report/report.md)).
- The SQLite boundary benchmark runs 17 adversarial schedules x 3 guard placements
  x 5 repetitions ([report](results/workflow_boundary/report.md)).

Caveats: the generator is deliberately simple, the model parameters are mostly
right by construction, and query duration is sensing effort, not real end-to-end
latency.

## Running it

The core, simulator, examples and tests are stdlib only (Python 3.11+):

```bash
python3 -m unittest discover -s tests -v
python3 examples/student_workflow.py      # local outbox demo, prints an audit trace
python3 examples/adaptive_workflow.py
python3 -m acv.experiment --config configs/main.json --output results/smoke-new --quick --workers 4
```

Figures need matplotlib (`pip install -e '.[report]'`). `scripts/reproduce.sh`
reruns every suite, regenerates the raw `episodes.jsonl` files (not checked in),
checks them with `scripts/verify_results.py` and rebuilds the reports.

## Layout

| Path | What |
|---|---|
| `acv/core.py` | constraint specs, Bayesian evidence ledger, finite-lookahead selector |
| `acv/adaptive.py` | exact adaptive single-opportunity planner |
| `acv/simulator.py` | hidden event trajectories, policies, outcomes |
| `acv/experiment.py` | parallel runner, summaries, source hashes |
| `acv/workflow.py` | bridge to a transactional local outbox |
| `acv/workflow_benchmark.py` | adversarial SQLite schedules with an independent SQL oracle |
| `configs/` | suite configs (primary, stress, sensitivity, depth diagnostic, adaptive) |
| `docs/` | formal model, evaluation protocol, integration notes, adaptive planner spec |
| `results/` | summaries, manifests and figures for every suite |
