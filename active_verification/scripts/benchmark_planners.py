#!/usr/bin/env python3
"""Measured planner latency and exact model-value comparisons; no environment acts.

Run on an otherwise idle machine. These are synthetic root beliefs, not an agent
benchmark. Every case is saved; runtime is excluded from the planning objective.
"""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import random
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from acv import ConstraintSpec, EvidenceLedger, choose_acv, choose_adaptive


def main():
    rng = random.Random(71003)
    output = ROOT / "results/planner_scaling"
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for count in range(2, 7):
        for case in range(12):
            specs = [ConstraintSpec(
                key=str(i), source="synthetic_scaling", violation_cost=rng.uniform(10, 30),
                prior_unsafe=rng.uniform(.02, .2), stationary_unsafe=rng.uniform(.05, .25),
                drift_rate=rng.uniform(0, .006), observation_error=rng.uniform(.005, .035),
                query_cost=rng.uniform(.04, .2), query_latency=rng.uniform(.5, 1.5),
            ) for i in range(count)]
            methods = ["bundle2", "bundle3", "adaptive2", "adaptive_full"]
            # Randomize measurement order to reduce a fixed order/cache effect.
            rng.shuffle(methods)
            for method in methods:
                times = []
                for _ in range(3):
                    ledger = EvidenceLedger(specs)
                    start = time.perf_counter_ns()
                    if method.startswith("bundle"):
                        decision = choose_acv(specs, ledger, 0, defer_cost=2, risk_limit=.1,
                                              max_bundle_size=int(method[-1]))
                    else:
                        decision = choose_adaptive(specs, ledger, 0, defer_cost=2, risk_limit=.1,
                                                   max_depth=2 if method == "adaptive2" else None)
                    times.append((time.perf_counter_ns() - start) / 1e6)
                rows.append(dict(predicates=count, case=case, method=method,
                                 specs=[asdict(s) for s in specs], decision=asdict(decision),
                                 milliseconds=times, median_ms=statistics.median(times)))
            values = {r["method"]: r["decision"]["expected_loss"] for r in rows[-4:]}
            assert values["adaptive_full"] <= min(values.values()) + 1e-10
            assert values["adaptive2"] <= values["bundle2"] + 1e-10
    raw = output / "cases.jsonl"
    raw.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    summary = []
    for count in range(2, 7):
        for method in ("bundle2", "bundle3", "adaptive2", "adaptive_full"):
            selected = [r for r in rows if r["predicates"] == count and r["method"] == method]
            latency = sorted(r["median_ms"] for r in selected)
            summary.append(dict(predicates=count, method=method, median_ms=statistics.median(latency),
                                max_case_median_ms=max(latency),
                                mean_model_loss=statistics.mean(r["decision"]["expected_loss"] for r in selected)))
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    sources = ["acv/core.py", "acv/adaptive.py", "scripts/benchmark_planners.py"]
    manifest = dict(created_utc=datetime.now(timezone.utc).isoformat(), seed=71003,
                    python=platform.python_version(), platform=platform.platform(),
                    conditions="Single process; three timings per case; no concurrent project experiment jobs.",
                    cases=60, methods=4, timings_per_case_method=3,
                    raw_sha256=hashlib.sha256(raw.read_bytes()).hexdigest(),
                    source_sha256={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in sources},
                    scope="Exact single-opportunity modeled value; neither global policy optimality nor observed safety.")
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
