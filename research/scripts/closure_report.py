"""Compare OSWorld runs of the Constraint Closure agent under different verification policies.

    python research/scripts/closure_report.py RESULT_DIR [RESULT_DIR ...]
    python research/scripts/closure_report.py BASELINE/Qwen3.8-27B RUN/closurefirst/Qwen3.8-27B

Each dir is one run (one policy, or the plain agent). Reads every <task>/result.txt, traj.jsonl and
closure.json. Prints one row per run with the proposal's metrics where they are observable on OSWorld,
plus the same rows restricted to tasks every run finished, and paired McNemar tests of every run
against the first one (tasks scored 1 count as solved).
"""
import argparse
import json
import math
import os
from statistics import mean


def load_tasks(root):
    tasks = {}
    for dirpath, _, files in os.walk(root):
        if "result.txt" not in files:
            continue
        task = {"result": None, "steps": 0, "closure": None}
        try:
            task["result"] = float(open(os.path.join(dirpath, "result.txt")).read().strip())
        except ValueError:
            pass
        if "traj.jsonl" in files:
            with open(os.path.join(dirpath, "traj.jsonl")) as f:
                task["steps"] = max((json.loads(l).get("step_num", 0) for l in f if l.strip()), default=0)
        if "closure.json" in files:
            with open(os.path.join(dirpath, "closure.json")) as f:
                task["closure"] = json.load(f)
        tasks[os.path.basename(dirpath)] = task
    return tasks


def row(name, tasks):
    scored = [t["result"] for t in tasks.values() if t["result"] is not None]
    planned = [t["closure"] for t in tasks.values() if t["closure"] and t["closure"].get("metrics")]
    r = {"run": name, "tasks": len(tasks),
         "success": 100 * mean(scored) if scored else None,
         "steps": mean(t["steps"] for t in tasks.values()) if tasks else None,
         "policy": planned[0].get("policy", "closurefirst") if planned else "none", "planned": len(planned)}
    if planned:
        m = lambda k: mean(c["metrics"].get(k, 0) or 0 for c in planned)
        passed = sum(sum(1 for e in c["events"] if e["event"] == "verified") for c in planned)
        stale = sum(c["metrics"].get("stale_verifications", 0) for c in planned)
        statuses = [s["status"] for c in planned for s in c["constraints"]]
        r.update({
            "verify_calls": m("verifications"),
            "stale_rate": 100 * stale / passed if passed else 0.0,
            "verified_at_end": 100 * statuses.count("VERIFIED") / len(statuses) if statuses else None,
            "failed_checks": m("failed_verifications"),
            "reopened": m("reopened_after_verify"),
            "premature_rejected": m("premature_verifications_rejected"),
            "commit_blocks": m("commit_blocks"),
            "unplanned_steps": m("unplanned_steps"),
            "ledger_only_turns": m("ledger_only_turns"),
            "learned_edges": m("learned_edges"),
            "closure_gain": mean(1 - c["objective"] / c["planner_objective"] for c in planned if c.get("planner_objective")) * 100
            if any(c.get("planner_objective") for c in planned) else None,
        })
    return r


COLS = [("run", "{}"), ("policy", "{}"), ("tasks", "{}"), ("success", "{:.1f}%"), ("steps", "{:.1f}"),
        ("verify_calls", "{:.2f}"), ("stale_rate", "{:.1f}%"), ("verified_at_end", "{:.1f}%"), ("failed_checks", "{:.2f}"),
        ("reopened", "{:.2f}"), ("premature_rejected", "{:.2f}"), ("commit_blocks", "{:.2f}"), ("unplanned_steps", "{:.2f}"),
        ("ledger_only_turns", "{:.2f}"), ("learned_edges", "{:.2f}"), ("closure_gain", "{:.1f}%")]


def mcnemar(a: dict, b: dict) -> tuple[int, int, float]:
    """Exact two-sided McNemar test on shared tasks: (only a solved, only b solved, p-value)."""
    shared = [k for k in a if k in b and a[k]["result"] is not None and b[k]["result"] is not None]
    only_a = sum(1 for k in shared if a[k]["result"] >= 1 > b[k]["result"])
    only_b = sum(1 for k in shared if b[k]["result"] >= 1 > a[k]["result"])
    n = only_a + only_b
    if n == 0:
        return only_a, only_b, 1.0
    tail = sum(math.comb(n, i) for i in range(min(only_a, only_b) + 1)) / 2 ** n
    return only_a, only_b, min(1.0, 2 * tail)


def table(rows):
    lines = ["| " + " | ".join(c for c, _ in COLS) + " |", "|" + "---|" * len(COLS)]
    for r in rows:
        lines.append("| " + " | ".join(fmt.format(r[c]) if r.get(c) is not None else "-" for c, fmt in COLS) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("result_dirs", nargs="+")
    args = ap.parse_args()
    runs = {os.path.basename(os.path.normpath(d)): load_tasks(d) for d in args.result_dirs}
    print(table([row(n, t) for n, t in runs.items()]))
    if len(runs) > 1:
        shared = set.intersection(*(set(t) for t in runs.values()))
        print(f"\nOn the {len(shared)} tasks every run finished:\n")
        print(table([row(n, {k: t[k] for k in shared}) for n, t in runs.items()]))
        names = list(runs)
        print(f"\nPaired McNemar tests against {names[0]}:\n")
        print("| run | solved only by it | solved only by " + names[0] + " | p |\n|---|---|---|---|")
        for n in names[1:]:
            b_only, a_only, p = mcnemar(runs[n], runs[names[0]])
            print(f"| {n} | {b_only} | {a_only} | {p:.3f} |")
    print("\nclosure_gain: reduction of sum_c w_c K_c versus the planner's order. stale_rate: passed verifications later "
          "invalidated by a step that can change the constraint.")


if __name__ == "__main__":
    main()
