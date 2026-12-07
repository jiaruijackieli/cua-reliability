"""Estimate simulator parameters from OSWorld runs of the Constraint Closure agent.

    python research/scripts/calibrate.py RESULT_DIR [RESULT_DIR ...]

OSWorld scores the task, not each constraint, so these are rough estimates:
  p_err   from the first check of each constraint at its closure point (before any repair):
          P(first check fails) = 1 - (1 - p_err)^writers, solved for one pooled p_err
  p_miss  an upper bound: tasks scored 0 with every constraint VERIFIED contain at least one missed
          violation, unless the planner left a requirement out (which is also counted here).
          P(task fails | all verified) = 1 - (1 - p_miss')^m for m constraints, where p_miss' is the
          chance a passed check is wrong (p_miss times the violation rate at check time)
  D misses learned edges per task (verified constraints that later failed / report_change during a step)
Prints the estimates and the simulator command that uses them.
"""
import argparse
import json
import os
import sys
from statistics import mean

sys.path.insert(0, os.path.dirname(__file__))
from closure_report import load_tasks  # noqa: E402


def first_checks(c: dict) -> list[tuple[bool, int]]:
    """(passed, number of believed writers) for each constraint's first verification."""
    steps = {s["id"]: s for s in c.get("schedule", [])}
    writers = {k["id"]: sum(1 for s in steps.values() if k["id"] in (s.get("affects") or []) and s.get("kind") != "verify")
               for k in c.get("constraints", [])}
    seen, out = set(), []
    for e in c.get("events", []):
        if e["event"] in ("verified", "verify_failed") and e["constraint"] not in seen:
            seen.add(e["constraint"])
            out.append((e["event"] == "verified", max(1, writers.get(e["constraint"], 1))))
    return out


def solve_p_err(checks: list[tuple[bool, int]], fail_rate: float) -> float:
    """Pooled estimate: the p with mean_checks(1 - (1 - p)^writers) = observed first-check failure rate."""
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if mean(1 - (1 - mid) ** w for _, w in checks) < fail_rate:
            lo = mid
        else:
            hi = mid
    return lo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("result_dirs", nargs="+")
    args = ap.parse_args()
    tasks = {}
    for d in args.result_dirs:
        for k, t in load_tasks(d).items():
            tasks[f"{d}:{k}"] = t
    planned = [t for t in tasks.values() if t["closure"] and t["closure"].get("metrics") and t["result"] is not None]
    if not planned:
        raise SystemExit("no tasks with closure.json and a score")

    checks = [x for t in planned for x in first_checks(t["closure"])]
    fail_rate = mean(0.0 if ok else 1.0 for ok, _ in checks) if checks else None
    p_err = solve_p_err(checks, fail_rate) if checks else None

    all_verified = [t for t in planned
                    if t["closure"]["constraints"] and all(c["status"] == "VERIFIED" for c in t["closure"]["constraints"])]
    failed_av = [t for t in all_verified if t["result"] < 1]
    m = mean(len(t["closure"]["constraints"]) for t in all_verified) if all_verified else None
    f = len(failed_av) / len(all_verified) if all_verified else None
    p_wrong_pass = 1 - (1 - f) ** (1 / m) if all_verified and f < 1 else None

    learned = mean(t["closure"]["metrics"].get("learned_edges", 0) for t in planned)
    print(f"tasks with a closure plan: {len(planned)} (scored 1: {sum(t['result'] >= 1 for t in planned)})")
    print(f"first checks: {len(checks)}, failed: {fail_rate:.1%}" if checks else "first checks: none")
    print(f"p_err estimate (per writer, from first checks): {p_err:.3f}" if p_err is not None else "p_err: n/a")
    if all_verified:
        print(f"tasks with every constraint VERIFIED: {len(all_verified)}, of which failed: {len(failed_av)} ({f:.1%}); "
              f"mean constraints {m:.1f}")
        print(f"upper bound on the chance a passed check is wrong: {p_wrong_pass:.3f}" if p_wrong_pass is not None
              else "every all-verified task failed: verifier or planner unusable")
    print(f"learned D edges per task: {learned:.2f}")
    print(f"ledger-only turns per task: {mean(t['closure']['metrics'].get('ledger_only_turns', 0) for t in planned):.2f}")
    if p_err is not None and p_wrong_pass is not None and fail_rate:
        # passed-check error = p_miss * P(violated at check) ~ p_miss * fail_rate / (1 - p_miss) -> solve for p_miss
        x = p_wrong_pass / fail_rate
        p_miss = min(0.9, x / (1 + x))
        print(f"implied p_miss (upper bound): {p_miss:.2f}")
        print("\nSimulator with these values:\n  cd research && PYTHONPATH=.:../OSWorld uv run --project ../OSWorld "
              f"python -m constraint_closure.sim.experiments --p-err {p_err:.3f} --p-miss {p_miss:.2f} "
              "--out sim_results_calibrated")


if __name__ == "__main__":
    main()
