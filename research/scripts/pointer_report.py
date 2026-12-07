"""Five-metric comparison of the Pointer arm with other arms (none, closure policies) on OSWorld.

    python research/scripts/pointer_report.py RUN/pointer/Qwen3.8-27B OTHER/none/Qwen3.8-27B OTHER/closurefirst/Qwen3.8-27B

Each dir is one arm (<domain>/<task>/ with result.txt, status.json, traj.jsonl, and pointer.json or closure.json).
Metrics (the project's standard set):
- success: mean score (partial credit) and solved count (score 1)
- time: per-task wall-clock from status.json (mean, median) and environment steps
- cost: executor tokens, Claude tokens and $ (gate + planner, or closure planner) at first-party rates of the model each task
  recorded (Sonnet 5.5 or Opus 5.5)
  (Bedrock bills separately: an estimate), GPU $ = run wall-clock x HOST_DOLLARS_PER_HOUR / tasks in the run
  when started-at.txt / finished-at.txt are next to the arm dir
- error detection: among failed or partial episodes, the share where the agent flagged a problem itself:
  ended with FAIL, a failed closure verification, or (Pointer) a revised plan (update/add/delete_milestone)
- recovery: among episodes with such a flag, the share that still scored 1
Tasks OSWorld marks "proxy": true are left out unless --include-proxy (no residential proxy; user, 2026-10-26).
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
from statistics import mean, median

from closure_report import mcnemar

HOST_DOLLARS_PER_HOUR = 3.36  # g7e.2xlarge on-demand, us-east-1
CLAUDE_RATES = {  # $ per million tokens, first-party; keyed by a substring of the recorded model id
    "sonnet-5-5": {"input_tokens": 2.0, "output_tokens": 10.0, "cache_read_input_tokens": 0.20,
                   "cache_creation_input_tokens": 2.5},
    "opus-5-5": {"input_tokens": 4.0, "output_tokens": 20.0, "cache_read_input_tokens": 0.20,
                 "cache_creation_input_tokens": 5.0},
}
REVISIONS = ("update_milestone", "add_milestone", "delete_milestone")
EXAMPLES = Path(__file__).resolve().parents[2] / "OSWorld/evaluation_examples/examples"


def is_proxy_task(task_dir):
    task_dir = Path(task_dir)
    example = EXAMPLES / task_dir.parent.name / (task_dir.name + ".json")
    return example.exists() and bool(json.loads(example.read_text()).get("proxy"))


def claude_dollars(usages, model):
    if not usages:
        return 0.0
    rates = next((r for key, r in CLAUDE_RATES.items() if key in (model or "")), None)
    if rates is None:
        raise ValueError(f"no Claude rates for model {model!r}")
    return sum(u.get(k, 0) * rate / 1e6 for u in usages for k, rate in rates.items())


def load_arm(root, include_proxy=False):
    tasks = {}
    for dirpath, _, files in os.walk(root, followlinks=True):
        if "result.txt" not in files or (not include_proxy and is_proxy_task(dirpath)):
            continue
        t = {"score": None, "steps": 0, "final": None, "seconds": None, "exec_in": 0, "exec_out": 0,
             "exec_calls": 0, "claude": [], "claude_model": None, "flagged": False, "pointer": None}
        try:
            t["score"] = float(open(os.path.join(dirpath, "result.txt")).read().strip())
        except ValueError:
            pass
        if "traj.jsonl" in files:
            steps = [json.loads(line) for line in open(os.path.join(dirpath, "traj.jsonl")) if line.strip()]
            t["steps"] = max((s.get("step_num", 0) for s in steps), default=0)
            t["final"] = steps[-1]["action"] if steps else None
        if "status.json" in files:
            status = json.load(open(os.path.join(dirpath, "status.json")))
            t["seconds"] = status.get("seconds")
            for call in status.get("inference") or []:
                usage = call.get("usage") or {}
                t["exec_in"] += usage.get("prompt_tokens", 0)
                t["exec_out"] += usage.get("completion_tokens", 0)
                t["exec_calls"] += 1
        if "pointer.json" in files:
            p = json.load(open(os.path.join(dirpath, "pointer.json")))
            t["pointer"] = p
            t["claude"] = [u for u in (p.get("gate_usage"), p.get("planner_usage")) if u]
            t["claude_model"] = p.get("claude_model")
            t["flagged"] = any(p.get("tool_counts", {}).get(r) for r in REVISIONS)
            if p.get("decision") and p["decision"].get("by") == "gate":
                t["final"] = "FAIL"
        if "closure.json" in files:
            c = json.load(open(os.path.join(dirpath, "closure.json")))
            t["claude"] = (c.get("plan") or {}).get("planner_usage") or []
            t["claude_model"] = (c.get("plan") or {}).get("planner_model")
            t["flagged"] = bool((c.get("metrics") or {}).get("failed_verifications"))
        t["flagged"] = t["flagged"] or t["final"] == "FAIL"
        tasks[os.path.basename(dirpath)] = t
    return tasks


def gpu_dollars_per_task(root):
    run = os.path.dirname(os.path.dirname(os.path.normpath(root)))
    try:
        times = [dt.datetime.fromisoformat(open(os.path.join(run, f)).read().strip().replace("Z", "+00:00"))
                 for f in ("started-at.txt", "finished-at.txt")]
    except (OSError, ValueError):
        return None
    evaluated = 0
    for dirpath, _, files in os.walk(run):
        if "result.txt" in files and "_infrastructure_attempts" not in dirpath:
            evaluated += 1
    hours = (times[1] - times[0]).total_seconds() / 3600
    return hours * HOST_DOLLARS_PER_HOUR / evaluated if evaluated else None


def row(name, tasks, gpu):
    ts = list(tasks.values())
    scored = [t["score"] for t in ts if t["score"] is not None]
    secs = [t["seconds"] for t in ts if t["seconds"] is not None]
    failed = [t for t in ts if t["score"] is not None and t["score"] < 1]
    flagged = [t for t in ts if t["flagged"]]
    claude = mean(claude_dollars(t["claude"], t["claude_model"]) for t in ts) if ts else 0
    return {"arm": name, "tasks": len(ts), "success": 100 * mean(scored) if scored else None,
            "solved": sum(s >= 1 for s in scored), "min_mean": mean(secs) / 60 if secs else None,
            "min_median": median(secs) / 60 if secs else None, "steps": mean(t["steps"] for t in ts) if ts else None,
            "exec_calls": mean(t["exec_calls"] for t in ts) if ts else None,
            "exec_in_k": mean(t["exec_in"] for t in ts) / 1e3 if ts else None,
            "exec_out_k": mean(t["exec_out"] for t in ts) / 1e3 if ts else None,
            "claude_usd": claude, "gpu_usd": gpu, "usd": claude + gpu if gpu is not None else None,
            "detection": 100 * sum(t["flagged"] for t in failed) / len(failed) if failed else None,
            "recovery": 100 * sum((t["score"] or 0) >= 1 for t in flagged) / len(flagged) if flagged else None,
            "flagged": len(flagged)}


COLS = [("arm", "{}"), ("tasks", "{}"), ("success", "{:.1f}%"), ("solved", "{}"), ("min_mean", "{:.1f}"),
        ("min_median", "{:.1f}"), ("steps", "{:.1f}"), ("exec_calls", "{:.1f}"), ("exec_in_k", "{:.0f}"),
        ("exec_out_k", "{:.1f}"), ("claude_usd", "${:.3f}"), ("gpu_usd", "${:.2f}"), ("usd", "${:.2f}"),
        ("detection", "{:.0f}%"), ("flagged", "{}"), ("recovery", "{:.0f}%")]


def table(rows):
    lines = ["| " + " | ".join(c for c, _ in COLS) + " |", "|" + "---|" * len(COLS)]
    for r in rows:
        lines.append("| " + " | ".join(fmt.format(r[c]) if r.get(c) is not None else "-" for c, fmt in COLS) + " |")
    return "\n".join(lines)


def pointer_details(name, tasks):
    lines = [f"\n### {name}: Pointer details\n", "| task | score | steps | gate | milestones (final) | decision | "
             "executor calls | tool calls | code share | phantom | compactions |", "|" + "---|" * 11]
    gui = {"click", "type", "scroll", "drag_and_drop", "hotkey", "hold_and_press", "open", "switch_applications",
           "close_application"}
    code = {"run_python", "run_bash", "write_file", "install_package", "run_background"}
    for task, t in sorted(tasks.items()):
        p = t["pointer"]
        if not p:
            continue
        counts = p.get("tool_counts", {})
        changing = sum(v for k, v in counts.items() if k in gui | code)
        plan = p.get("final_plan") or {}
        done = sum(m["status"] == "completed" for m in plan.get("milestones", []))
        gate = p.get("gate") or {}
        decision = (p.get("decision") or {}).get("action", "-")
        lines.append(f"| {task[:8]} | {t['score']} | {t['steps']} | "
                     f"{'infeasible' if gate.get('infeasible') else 'feasible' if gate else '-'} | "
                     f"{done}/{len(plan.get('milestones', []))} | {decision} | {p.get('executor_calls')} | "
                     f"{sum(counts.values())} | "
                     f"{100 * sum(v for k, v in counts.items() if k in code) / changing if changing else 0:.0f}% | "
                     f"{len(p.get('unknown_tools', []))} | {len(p.get('compactions', []))} |")
    lines.append("\ncode share: run_python/run_bash/write_file/install/background among state-changing calls "
                 "(the rest are GUI). phantom: calls to tools that do not exist.")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("arm_dirs", nargs="+", help="first = Pointer arm; others are compared with it")
    ap.add_argument("--include-proxy", action="store_true", help="also count proxy-tagged tasks")
    args = ap.parse_args()
    if not args.include_proxy:
        print("Proxy-tagged tasks left out (no residential proxy). --include-proxy counts them.\n")
    arms = {}
    for d in args.arm_dirs:
        name = os.path.basename(os.path.dirname(os.path.normpath(d)))  # policy dir (pointer / none / closurefirst)
        arms[name if name not in arms else d] = (load_arm(d, args.include_proxy), gpu_dollars_per_task(d))
    print(table([row(n, t, g) for n, (t, g) in arms.items()]))
    if len(arms) > 1:
        shared = set.intersection(*(set(t) for t, _ in arms.values()))
        print(f"\nOn the {len(shared)} tasks every arm finished:\n")
        print(table([row(n, {k: t[k] for k in shared}, g) for n, (t, g) in arms.items()]))
        names = list(arms)
        first = {k: {"result": v["score"]} for k, v in arms[names[0]][0].items()}
        print(f"\nPaired McNemar tests of {names[0]} against each arm:\n")
        print(f"| arm | solved only by {names[0]} | solved only by the arm | p |\n|---|---|---|---|")
        for n in names[1:]:
            other = {k: {"result": v["score"]} for k, v in arms[n][0].items()}
            a_only, b_only, p = mcnemar(first, other)
            print(f"| {n} | {a_only} | {b_only} | {p:.3f} |")
    for n, (t, _) in arms.items():
        if any(x["pointer"] for x in t.values()):
            print(pointer_details(n, t))
    print("\nmin: per-task wall-clock minutes. exec_*: executor LLM calls and tokens (k) per task. claude_usd: gate + "
          "planner (or closure planner) at first-party rates of the recorded model. gpu_usd: run host-hours x "
          f"${HOST_DOLLARS_PER_HOUR}/h shared over the run's tasks. detection: flagged share of failed/partial "
          "episodes; recovery: solved share of flagged episodes.")


if __name__ == "__main__":
    main()
