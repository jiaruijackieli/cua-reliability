"""Plan-only audit of the HAB closurefirst planner (no executor, no GPU): per task, open its start page in HAB's
environment, build the instruction exactly as the agent does, run HABClosurePlanner on the start screenshot, and save
the plan, graph, schedule, cost and time. For tuning on the dev split; the planner never sees eval files (the eval
descriptions are written to the audit only for the human reviewer, with --show-evals).

    cd HealthAdminBench && PYTHONPATH=.:../research:../research/vendor .venv/bin/python \
        ../research/scripts/hab_closure_plan_audit.py --tasks-file ../research/hab_dev8.json --out OUT [--show-evals]
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# this directory holds hab_pointer.py, which would shadow the hab_pointer package
sys.path = [p for p in sys.path if Path(p or ".").resolve() != Path(__file__).resolve().parent]

from harness.config.task_schema import load_task
from harness.environment import EpicEnvironment
from harness.prompts import PromptMode

from hab_pointer.agent import _NoKnowledge, task_instruction
from hab_pointer.closure import HABClosurePlanner

SONNET = (3.0, 15.0, 0.3, 3.75)  # $/M in, out, cache read, cache write (first-party Sonnet 5.5 estimate)


def cost(u: dict) -> float:
    return (u.get("input_tokens", 0) * SONNET[0] + u.get("output_tokens", 0) * SONNET[1]
            + u.get("cache_read_input_tokens", 0) * SONNET[2] + u.get("cache_creation_input_tokens", 0) * SONNET[3]) / 1e6


def audit(path: str, args) -> dict:
    task = load_task(path)
    env = EpicEnvironment(task, env_base_url=args.url, headless=True, include_axtree=False)
    try:
        obs = env.reset()
        shot = env.page.screenshot(type="png")
    finally:
        env.close()
    instruction = task_instruction(obs, PromptMode.GENERAL, args.benchmark_date)  # the observation the agent gets
    planner = HABClosurePlanner(_NoKnowledge(), effort=args.effort, graph_samples=args.graph_samples,
                                graph_mode=args.graph_mode, result_checks=args.result_checks)
    t0 = time.monotonic()
    plan = planner.run(instruction, shot)
    usage = planner.usage_totals()
    rec = {"task": task.id, "seconds": round(time.monotonic() - t0, 1), "usd": round(cost(usage), 4),
           "milestones": [m.description for m in plan.milestones], "closure_plan": planner.info,
           "instruction": instruction}
    if args.show_evals:
        rec["evals"] = [f"[{e.get('type')}] {e.get('description')}" for e in json.loads(Path(path).read_text())["evals"]]
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks-file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--url", default="http://localhost:3002")
    ap.add_argument("--effort", default="high")
    ap.add_argument("--graph-samples", type=int, default=1)
    ap.add_argument("--benchmark-date", action="store_true")
    ap.add_argument("--graph-mode", choices=["typed", "base"], default="typed")
    ap.add_argument("--result-checks", choices=["milestone", "inline"], default="inline")
    ap.add_argument("--show-evals", action="store_true", help="add eval descriptions to the audit (reviewer only)")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tasks = json.loads(Path(args.tasks_file).read_text())["tasks"]
    with ThreadPoolExecutor(args.workers) as pool:
        recs = list(pool.map(lambda t: audit(t, args), tasks))
    lines = ["| task | milestones | checkpoints | case files | constraints | s | $ |", "|---|---|---|---|---|---|---|"]
    for r in recs:
        (out / f"{r['task']}.json").write_text(json.dumps(r, indent=2, default=str))
        ms = r["milestones"]
        g = (r["closure_plan"] or {}).get("graph") or {}
        lines.append(f"| {r['task']} | {len(ms)} | {sum(m.startswith('Checkpoint:') for m in ms)} | "
                     f"{sum('Case file:' in m for m in ms)} | {len(g.get('constraints') or [])} | {r['seconds']} | "
                     f"{r['usd']} |")
    n = len(recs) or 1
    lines.append(f"| mean | {sum(len(r['milestones']) for r in recs) / n:.1f} | | | | "
                 f"{sum(r['seconds'] for r in recs) / n:.0f} | {sum(r['usd'] for r in recs) / n:.3f} |")
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
