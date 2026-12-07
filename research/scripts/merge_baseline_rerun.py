"""Combine the 2026-10-22 baseline with the 2026-10-24 parser-fix rerun.

Each task takes the rerun's result where one exists, else the original. Tasks
whose original trajectory never hit the format slip behave identically under
the repaired parser, so the merged table is the full parser-fixed baseline.
"""
import json
from pathlib import Path
import sys

MODELS = ("Qwen3.5-9B", "UI-Mate-9B", "Qwen3.8-27B")


def load(root, model, domain, task):
    p = root / model / domain / task / "status.json"
    return json.loads(p.read_text()) if p.exists() else None


def main(original, rerun):
    original, rerun = Path(original), Path(rerun)
    tasks = json.loads((original / "tasks.json").read_text())
    rows, details, changed = [], [], []
    for model in MODELS:
        statuses, n_rerun, repairs, calls = [], 0, 0, 0
        for domain, ids in tasks.items():
            for task in ids:
                old, new = load(original, model, domain, task), load(rerun, model, domain, task)
                s = new or old or {"model": model, "domain": domain, "task_id": task,
                                   "status": "pending", "score": None}
                s["source"] = "rerun" if new else "original"
                n_rerun += bool(new)
                for i in s.get("inference", []):
                    calls += 1
                    repairs += bool(i.get("format_repairs"))
                if new and old:
                    changed.append((model, task, old.get("score"), new.get("score"),
                                    len(old.get("inference", [])), len(new.get("inference", []))))
                statuses.append(s)
        done = [s for s in statuses if s["status"] == "evaluated"]
        score = sum(s["score"] for s in done)
        rows.append({"model": model, "evaluated": len(done), "rerun_tasks": n_rerun,
                     "infrastructure_errors": sum(s["status"] == "infrastructure_error" for s in statuses),
                     "solved": sum(s["score"] >= 1 for s in done),
                     "mean_score_evaluated": score / len(done) if done else None,
                     "mean_score_all_30": score / 30 if len(done) == 30 else None,
                     "repaired_responses": repairs, "model_calls": calls})
        details.extend(statuses)
    (rerun / "merged_report.json").write_text(json.dumps({"models": rows, "tasks": details}, indent=2) + "\n")
    lines = ["# OSWorld baseline with response-format repair (merged)", "",
             "Original 2026-10-22 run plus 2026-10-24 rerun of every task that hit the <action>/<tool_call> "
             "format slip (all Qwen3.8-27B, 4 Qwen3.5-9B). Settings otherwise unchanged: shared UI-Mate harness, "
             "instruction only, thinking on, BF16, 50 steps, single trial.", "",
             "| Model | Evaluated | From rerun | Infra errors | Solved | Mean score | Repaired responses |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        mean = f"{100 * r['mean_score_evaluated']:.1f}%" if r["mean_score_evaluated"] is not None else "—"
        lines.append(f"| {r['model']} | {r['evaluated']}/30 | {r['rerun_tasks']} | {r['infrastructure_errors']} | "
                     f"{r['solved']} | {mean} | {r['repaired_responses']}/{r['model_calls']} |")
    lines += ["", "Rerun tasks (original → rerun):", "", "| Model | Task | Score | Steps |", "|---|---|---|---|"]
    for model, task, s0, s1, n0, n1 in changed:
        lines.append(f"| {model} | {task[:8]} | {s0} → {s1} | {n0} → {n1} |")
    lines += ["", "Repaired responses: model calls whose output needed the format repair to parse. "
              "Original-run tasks predate the repair and report 0."]
    (rerun / "merged_report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(*sys.argv[1:3])
