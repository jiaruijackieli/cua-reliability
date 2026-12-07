"""Report completed scores, pending tasks and infrastructure errors separately."""
import json
from pathlib import Path
import sys


def main(root):
    root = Path(root)
    tasks = json.loads((root / "tasks.json").read_text())
    rows = []
    details = []
    for model in ("Qwen3.5-9B", "UI-Mate-9B", "Qwen3.8-27B"):
        statuses = []
        for domain, ids in tasks.items():
            for task in ids:
                p = root / model / domain / task / "status.json"
                status = json.loads(p.read_text()) if p.exists() else {
                    "model": model, "domain": domain, "task_id": task, "status": "pending", "score": None}
                statuses.append(status)
        done = [s for s in statuses if s["status"] == "evaluated"]
        errors = [s for s in statuses if s["status"] == "infrastructure_error"]
        score = sum(s["score"] for s in done)
        rows.append({"model": model, "evaluated": len(done), "infrastructure_errors": len(errors),
                     "pending_or_running": 30 - len(done) - len(errors),
                     "score_sum": score, "mean_score_evaluated": score / len(done) if done else None,
                     "mean_score_all_30": score / 30 if len(done) == 30 else None})
        details.extend(statuses)
    (root / "report.json").write_text(json.dumps({"models": rows, "tasks": details}, indent=2) + "\n")
    lines = ["# OSWorld baseline: previous 30 multi_apps tasks", "",
             "Shared GUI prompt with an XML syntax example and UI-Mate parser; instruction only, thinking on, BF16, 50 steps, three environments per model. Two 9B models share the GPU concurrently; 27B follows. No closure policies or task demonstrations. Single trial per task.", "",
             "| Model | Evaluated | Infra errors | Pending/running | Mean score (evaluated) |", "|---|---:|---:|---:|---:|"]
    for r in rows:
        mean = f"{100*r['mean_score_evaluated']:.1f}%" if r['mean_score_evaluated'] is not None else "—"
        lines.append(f"| {r['model']} | {r['evaluated']}/30 | {r['infrastructure_errors']} | {r['pending_or_running']} | {mean} |")
    lines += ["", "Incomplete runs have no full-set score. Infrastructure errors are not scored as model failures."]
    (root / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1])
