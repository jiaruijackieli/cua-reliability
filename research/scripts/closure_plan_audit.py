"""Offline audit of the closurefirst planning module: plan OSWorld task instructions (no VM, no screenshot) with
the old and the tuned closure planner and compare the milestone lists Pointer's executor would get.

    cd research && PYTHONPATH=.:../OSWorld:vendor uv run --project ../OSWorld python scripts/closure_plan_audit.py \
        --tasks /tmp/closure_dev12.json --out testing_results/closure-plan-audit-20261102

--tasks is {domain: [task_id, ...]} (use tasks outside pilot_multi30: that set is the test set).
Variants:
  old    planner.PLANNER_SYSTEM_PROMPT (click-level actions), ratio_ls, no derived constraints, one milestone
         per schedule step (the first Pointer-harness closurefirst, 2026-11-02 morning)
  tuned  ClosurePlanner defaults (milestone prompt, derived constraints, exact rule, unrelated in place,
         merged checkpoints)
"""
import argparse
import concurrent.futures
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "research"), str(ROOT / "research/vendor"), str(ROOT / "OSWorld")]

from constraint_closure.closure import build_schedule  # noqa: E402
from constraint_closure.graph import COMMIT, VERIFY  # noqa: E402
from constraint_closure.planner import PLANNER_SYSTEM_PROMPT, plan_task  # noqa: E402
from pointer_harness.claude_agents import CLAUDE_MODEL  # noqa: E402
from pointer_harness.closure_planner import ClosurePlanner, StreamingClaudeClient  # noqa: E402

PROCEDURAL = re.compile(r"^(click|press|type|select|right-click|double-click|scroll|drag|go to|navigate|use the|"
                        r"open the .* menu|choose)\b", re.I)
RATES = {"input_tokens": 2e-6, "output_tokens": 10e-6}  # Sonnet 5.5 first-party $/token


def old_plan(instruction, effort):
    client = StreamingClaudeClient(effort=effort)
    start = time.monotonic()
    graph, info = plan_task(client, CLAUDE_MODEL, instruction, None, retries=3, planner_system=PLANNER_SYSTEM_PROMPT)
    schedule = build_schedule(graph, "closurefirst", "ratio_ls")
    texts = []
    for s in schedule.steps:
        if s.kind == VERIFY:
            c = next(c for c in graph.constraints if c.id == s.verifies)
            texts.append(f"Check that {c.description}" + (f" ({c.check})" if c.check else "") + ". No later milestone "
                         "should change this; if it does not hold, fix it now, and avoid changing it again afterwards.")
        elif s.kind == COMMIT:
            texts.append(f"{s.description} (final/irreversible: only once every check above holds)")
        else:
            texts.append(s.description)
    return texts, graph, schedule, client.usage, time.monotonic() - start


def tuned_plan(instruction, effort):
    planner = ClosurePlanner(None, CLAUDE_MODEL, effort)
    start = time.monotonic()
    plan = planner.run(instruction, None)
    from constraint_closure.graph import TaskGraph
    graph = TaskGraph.from_dict(planner.info["graph"]) if "graph" in planner.info else None
    return [m.description for m in plan.milestones], graph, planner.info.get("schedule"), planner.client.usage, \
        time.monotonic() - start


def metrics(texts, graph, schedule, usage, seconds):
    actions = [a for a in graph.actions] if graph else []
    order = schedule.order if hasattr(schedule, "order") else (schedule or {}).get("order", [])
    planner = schedule.planner_order if hasattr(schedule, "planner_order") else (schedule or {}).get("planner_order", [])
    checks = sum(t.startswith(("Checkpoint:", "Check that")) for t in texts)
    return {
        "milestones": len(texts), "checkpoints": checks, "work_milestones": len(texts) - checks,
        "constraints": len(graph.constraints) if graph else 0, "d_edges": sum(len(a.affects) for a in actions),
        "procedural": sum(bool(PROCEDURAL.match(a.description.strip())) for a in actions),
        "moved": sum(a != b for a, b in zip(order, planner)),
        "chars": sum(len(t) for t in texts), "seconds": round(seconds, 1),
        "dollars": round(sum(u.get(k, 0) * r for u in usage for k, r in RATES.items()), 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--effort", default="high")
    ap.add_argument("--variants", nargs="+", default=["old", "tuned"])
    args = ap.parse_args()
    examples = ROOT / "OSWorld/evaluation_examples/examples"
    tasks = [(d, t, json.loads((examples / d / f"{t}.json").read_text())["instruction"])
             for d, ids in json.loads(Path(args.tasks).read_text()).items() for t in ids]
    fns = {"old": old_plan, "tuned": tuned_plan}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    def one(job):
        variant, (domain, task_id, instruction) = job
        try:
            texts, graph, schedule, usage, seconds = fns[variant](instruction, args.effort)
            return {"variant": variant, "domain": domain, "task_id": task_id, "instruction": instruction,
                    "plan": texts, **metrics(texts, graph, schedule, usage, seconds)}
        except Exception as e:
            return {"variant": variant, "domain": domain, "task_id": task_id, "instruction": instruction,
                    "error": str(e)}
    jobs = [(v, t) for v in args.variants for t in tasks]
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(one, jobs))
    (out / "audit.json").write_text(json.dumps(rows, indent=1))
    keys = ["milestones", "checkpoints", "work_milestones", "constraints", "d_edges", "procedural", "moved",
            "chars", "seconds", "dollars"]
    lines = ["| variant | tasks ok | " + " | ".join(keys) + " |", "|---|---|" + "---|" * len(keys)]
    for v in args.variants:
        ok = [r for r in rows if r["variant"] == v and "error" not in r]
        lines.append(f"| {v} | {len(ok)}/{len(tasks)} | " + " | ".join(
            f"{sum(r[k] for r in ok) / len(ok):.2f}" if ok else "-" for k in keys) + " |")
    lines += ["", "Per-task milestones:"]
    for d, t, instruction in tasks:
        lines += ["", f"### {d}/{t}", f"> {instruction}"]
        for r in rows:
            if r["task_id"] == t:
                lines.append(f"**{r['variant']}**" + (f" ERROR {r['error']}" if "error" in r else ""))
                lines += [f"{i}. {m}" for i, m in enumerate(r.get("plan", []), 1)]
    (out / "audit.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:2 + len(args.variants)]))


if __name__ == "__main__":
    main()
