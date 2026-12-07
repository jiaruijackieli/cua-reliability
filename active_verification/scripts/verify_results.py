#!/usr/bin/env python3
"""Check recorded experiment hashes, deterministic reruns, and accounting."""
from pathlib import Path
import hashlib
import json
import math
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from acv.simulator import Scenario, run_episode


def main():
    total = 0
    for suite in ("main", "stress", "sensitivity", "depth_diagnostic", "adaptive_validation", "adaptive_stress"):
        path = ROOT/"results"/suite
        manifest = json.loads((path/"manifest.json").read_text())
        raw = path/"episodes.jsonl"
        assert hashlib.sha256(raw.read_bytes()).hexdigest() == manifest["episodes_sha256"], suite
        rows = [json.loads(line) for line in raw.read_text().splitlines()]
        assert len(rows) == manifest["episodes"]
        assert sum(r["decisions"] for r in rows) == manifest["total_decisions"]
        keys = {(r["scenario"],r["seed"],r["policy"]) for r in rows}
        assert len(keys) == len(rows), "duplicate episode"
        expected_keys = {(s["name"], seed, policy) for s in manifest["effective_scenarios"]
                         for seed in manifest["effective_seeds"] for policy in manifest["config"]["policies"]}
        assert keys == expected_keys, (suite, "incomplete or unexpected paired design")
        for row in rows:
            assert row["acts"] == row["safe_acts"] + row["unsafe_acts"]
            assert row["horizon"] == row["acts"] + row["missed_safe"] + row["correct_deferrals"]
            assert math.isclose(row["objective_loss"],row["harm"]+row["query_cost"]+row["modeled_defer_loss"])
            assert math.isclose(row["safe_completion"],row["safe_acts"]/row["horizon"])
        # Re-run one ACV and one stronger-baseline episode, not only cached hashes.
        scenarios={s["name"]:s for s in manifest["effective_scenarios"]}
        for policy in ("acv", "refresh_shortcircuit", "acv_adaptive_two", "acv_adaptive"):
            if policy not in manifest["config"]["policies"]:
                continue
            row=next(r for r in rows if r["policy"]==policy)
            replay=run_episode(Scenario(**scenarios[row["scenario"]]),row["seed"],policy,
                               **manifest["policy_parameters"])
            assert row==replay,(suite,policy,"replay mismatch")
        # Core and simulator hashes establish which experiment implementation ran.
        for file in ("acv/core.py","acv/simulator.py","acv/experiment.py","acv/adaptive.py"):
            assert hashlib.sha256((ROOT/file).read_bytes()).hexdigest()==manifest["source_sha256"][file],file
        print(f"{suite}: {len(rows):,} episodes verified; exact matched-seed replay passed")
        total += len(rows)
    legacy = json.loads((ROOT/"results/legacy_episode_hashes.json").read_text())
    for suite, expected in legacy["episodes_sha256"].items():
        assert hashlib.sha256((ROOT/"results"/suite/"episodes.jsonl").read_bytes()).hexdigest() == expected, (suite,"legacy output changed")
    print("All four legacy raw-output hashes are unchanged by the added policy.")
    freeze = json.loads((ROOT/"results/adaptive_design_freeze.json").read_text())
    for file, expected in freeze["config_sha256"].items():
        assert hashlib.sha256((ROOT/file).read_bytes()).hexdigest() == expected, (file,"frozen config changed")
    from acv.workflow_benchmark import verify_artifacts
    boundary = verify_artifacts(ROOT/"results/workflow_boundary")
    boundary_manifest = json.loads((ROOT/"results/workflow_boundary/manifest.json").read_text())
    for file, expected in boundary_manifest["source_sha256"].items():
        assert hashlib.sha256((ROOT/file).read_bytes()).hexdigest() == expected, (file,"boundary source changed")
    print(f"Reconstructed and independently checked {boundary['verified_runs']} SQLite schedule runs.")
    scaling = ROOT/"results/planner_scaling"
    timing_manifest = json.loads((scaling/"manifest.json").read_text())
    assert hashlib.sha256((scaling/"cases.jsonl").read_bytes()).hexdigest() == timing_manifest["raw_sha256"]
    for file, expected in timing_manifest["source_sha256"].items():
        assert hashlib.sha256((ROOT/file).read_bytes()).hexdigest() == expected, (file,"scaling source changed")
    report_manifest = json.loads((ROOT/"results/adaptive_report/manifest.json").read_text())
    for file, expected in report_manifest["input_sha256"].items():
        assert hashlib.sha256((ROOT/file).read_bytes()).hexdigest() == expected, (file,"report input changed")
    print("Planner timing records and adaptive report inputs match their source/data hashes.")
    print(f"Verified {total:,} episodes. No external application results are claimed.")


if __name__ == "__main__":
    main()
