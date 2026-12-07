"""Build failed_subtasks.csv and run_summary.csv from HAB results of every HAB run."""
import csv, json, os
from collections import Counter
TR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "testing_results")
RUNS = [  # (run label, arm, executor/models, results file)
 ("pointer-hab-10task-20261111", "pointer", "Sonnet 5.5 planner + Qwen3.8-27B, screenshot", "pointer-hab-10task-20261111/results.json"),
 ("casefile-hab-10task-20261115", "casefile v1", "Opus 5.5 all roles, both", "casefile-hab-10task-20261115/results.json"),
 ("casefile-hab-dev20-20261115", "casefile v1", "Opus 5.5 all roles, both", "casefile-hab-dev20-20261115/results.json"),
 ("casefile-hab-dev20-v2-20261115", "casefile v2", "Opus 5.5 all roles, both", "casefile-hab-dev20-v2-20261115/results.json"),
 ("casefile-hab-v3check-20261115", "casefile v3", "Opus 5.5 all roles, both", "casefile-hab-v3check-20261115/results.json"),
 ("closurefirst-hab-dev8-20261115", "closurefirst", "Sonnet 5.5 planner + Qwen3.8-27B, screenshot", "closurefirst-hab-dev8-20261115/results-closurefirst.json"),
 ("closurefirst-vs-pointer-hab-10task-20261116", "closurefirst", "Sonnet 5.5 planner + Qwen3.8-27B, screenshot", "closurefirst-vs-pointer-hab-10task-20261116/results-closurefirst.json"),
 ("closurefirst-vs-pointer-hab-10task-20261116", "pointer", "Sonnet 5.5 planner + Qwen3.8-27B, screenshot", "closurefirst-vs-pointer-hab-10task-20261116/results.json"),
]
rows, summ = [], []
for run, arm, models, f in RUNS:
    res = json.load(open(os.path.join(TR, f)))
    n = len(res); solved = sum(r["run"]["passed"] for r in res)
    mean = sum(r["run"]["percentage"] for r in res) / n
    nsub = sum(len(r["run"]["eval_results"]) for r in res)
    nfail = sum(not e["success"] for r in res for e in r["run"]["eval_results"])
    summ.append(dict(run=run, arm=arm, models=models, tasks=n, solved=solved, mean_subtask_pct=round(mean, 1),
                     failed_episodes=n - solved, subtasks=nsub, failed_subtasks=nfail))
    for r in res:
        if r["run"]["passed"]: continue
        for e in r["run"]["eval_results"]:
            if e["success"]: continue
            rows.append(dict(run=run, arm=arm, task=r["task"], kind=r["kind"], task_pct=round(r["run"]["percentage"], 1),
                             check_type=e["type"], subtask=e["description"], message=e["message"]))
with open("failed_subtasks.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
with open("run_summary.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(summ[0])); w.writeheader(); w.writerows(summ)
print(len(rows), "failed subtasks in", sum(s["failed_episodes"] for s in summ), "failed episodes")
print(Counter(r["check_type"] for r in rows)); print(Counter(r["kind"] for r in rows))
print(Counter((r["task"]) for r in rows).most_common())
