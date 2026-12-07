"""Report for a casefile run on HealthAdminBench (scripts/hab_casefile.py): the five standard metrics + per-task detail.

    python research/scripts/casefile_hab_report.py RUN [--compare RUN2/pointer/Qwen3.8-27B]

Score = HAB points / max (0-1); solved = every subtask passed (HAB task success, the headline).
Claude $ = Opus 5.5 tokens at first-party rates (Bedrock bills separately: an estimate). When harvest/operator/audits run
on an open model (executor_model), GPU $ = run wall-clock x host $/h / scored tasks (pointer_report.gpu_dollars_per_task);
all-Opus runs have no GPU.
Detection = failed (unsolved) episodes the agent flagged itself: any rejected pre-commit audit, any failing
final-audit verdict, or an unverified end. Recovery = flagged episodes that still ended solved.
Strict detection = unsolved episodes whose FINAL audit still reported a failure (what an operator would escalate);
false alarms = solved episodes left unresolved by the final audit.
"""
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pointer_report import gpu_dollars_per_task  # noqa: E402


def load(run: Path) -> dict:
    tasks = {}
    for d in sorted(p for p in (run / "casefile").glob("*/*") if (p / "casefile.json").exists()):
        if ".attempt-" in d.name:
            continue
        c = json.loads((d / "casefile.json").read_text())
        hab = json.loads((d / "hab_result.json").read_text()) if (d / "hab_result.json").exists() else {}
        hr = hab.get("run") or {}
        evals = hr.get("eval_results") or []
        score = float((d / "result.txt").read_text()) if (d / "result.txt").exists() else None
        tasks[d.name] = {"c": c, "score": score, "solved": bool(hr.get("passed")) if hr else (score == 1.0),
                         "ok": sum(1 for e in evals if e.get("success")), "n": len(evals),
                         "failed_evals": [e.get("description") for e in evals if not e.get("success")]}
    return tasks


def summary(tasks: dict) -> dict:
    scored = {k: t for k, t in tasks.items() if t["score"] is not None}
    mins = [t["c"]["seconds"] / 60 for t in scored.values()]
    failed = [t for t in scored.values() if not t["solved"]]
    flagged = [t for t in scored.values() if t["c"].get("flagged")]
    usd = [t["c"]["usage"]["usd"] for t in scored.values()]
    return {
        "tasks": len(scored), "success": statistics.mean(t["score"] for t in scored.values()) if scored else 0,
        "solved": sum(t["solved"] for t in scored.values()),
        "min_mean": statistics.mean(mins) if mins else 0, "min_median": statistics.median(mins) if mins else 0,
        "steps": statistics.mean(t["c"]["steps"] for t in scored.values()) if scored else 0,
        "usd": statistics.mean(usd) if usd else 0,
        "in_k": statistics.mean(t["c"]["usage"].get("input_tokens", 0) + t["c"]["usage"].get(
            "cache_read_input_tokens", 0) + t["c"]["usage"].get("cache_creation_input_tokens", 0)
                                for t in scored.values()) / 1e3 if scored else 0,
        "out_k": statistics.mean(t["c"]["usage"].get("output_tokens", 0) for t in scored.values()) / 1e3
        if scored else 0,
        "det": (sum(t["c"].get("flagged") for t in failed), len(failed)),
        "det_strict": (sum(t["c"].get("unresolved_at_end") for t in failed), len(failed)),
        "false_alarm": (sum(t["c"].get("unresolved_at_end") for t in scored.values() if t["solved"]),
                        sum(t["solved"] for t in scored.values())),
        "recovery": (sum(t["solved"] for t in flagged), len(flagged)),
        "operator": sorted({t["c"].get("executor_model") or t["c"]["model"] for t in scored.values()} - {None}),
        "parse_errors": sum((t["c"].get("executor_usage") or {}).get("parse_errors", 0) for t in scored.values()),
        "exec_calls": statistics.mean((t["c"].get("executor_usage") or {}).get("calls", 0) for t in scored.values())
        if scored else 0,
    }


def pct(pair) -> str:
    a, b = pair
    return f"{100 * a / b:.0f}% ({a}/{b})" if b else f"- (0/0)"


def main():
    run = Path(sys.argv[1])
    tasks = load(run)
    s = summary(tasks)
    open_operator = any(t["c"].get("executor_usage") for t in tasks.values())
    gpu = gpu_dollars_per_task(str(run / "casefile" / "x")) if open_operator else 0.0
    ops = ", ".join(o for o in s["operator"] if o)
    roles = (f"every role on {ops}" if any(t["c"].get("planner") == "open" for t in tasks.values())
             else f"planner Opus 5.5, open roles {ops}" if open_operator else "every role on Opus 5.5")
    print(f"# casefile ({roles}) on HealthAdminBench v3: {s['tasks']} tasks scored\n")
    config = run / "casefile" / "config.json"
    if config.exists():
        planned = {Path(t).stem for t in json.loads(config.read_text()).get("tasks", [])}
        missing = sorted(planned - {k for k, t in tasks.items() if t["score"] is not None})
        if missing:
            print(f"**{len(missing)} of {len(planned)} planned tasks have no score: {', '.join(missing)}**\n")
    hangs = [k for k, t in tasks.items() if t["c"].get("outcome") == "harness_hang"]
    if hangs:
        print(f"**harness hang (scored 0, counted): {', '.join(hangs)}**\n")
    if open_operator:
        print(f"open-model calls/task {s['exec_calls']:.1f}, unusable answers (re-asked) {s['parse_errors']}; "
              f"GPU $/task {'-' if gpu is None else format(gpu, '.2f')}\n")
    total = s["usd"] + (gpu or 0)
    print("| arm | tasks | task success (solved) | subtask score | min mean | min median | steps | in k tok | "
          "out k tok | Claude $/task | GPU $/task | total $/task | detection | strict detection | false alarms | "
          "recovery |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    print(f"| casefile | {s['tasks']} | {s['solved']}/{s['tasks']} ({100 * s['solved'] / max(1, s['tasks']):.0f}%) | "
          f"{100 * s['success']:.1f}% | {s['min_mean']:.1f} | {s['min_median']:.1f} | {s['steps']:.1f} | "
          f"{s['in_k']:.0f} | {s['out_k']:.1f} | ${s['usd']:.2f} | {'-' if gpu is None else f'${gpu:.2f}'} | "
          f"${total:.2f} | {pct(s['det'])} | {pct(s['det_strict'])} | "
          f"{pct(s['false_alarm'])} | {pct(s['recovery'])} |\n")
    head = ["task", "score", "solved", "subtasks", "steps", "cap", "min", "$", "outcome", "stopped_by", "screens",
            "deliverables", "review fixes", "audits (rej)", "final rounds", "overrides", "blocked"]
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for name, t in tasks.items():
        c = t["c"]
        wo = c.get("work_order") or {}
        print(f"| {name} | {'-' if t['score'] is None else format(t['score'], '.3f')} | "
              f"{t['solved']} | {t['ok']}/{t['n']} | {c['steps']} | {c['step_limit']} | {c['seconds'] / 60:.0f} | "
              f"{c['usage']['usd']:.2f} | {c['outcome']} | {c['stopped_by']} | {c['evidence_screens']} | "
              f"{len(wo.get('deliverables') or [])} | {len(c.get('review_issues') or [])} | {c['precommit_audits']} ({c['precommit_rejections']}) | "
              f"{c['final_audit_rounds']} | {len(c.get('overrides') or [])} | {len(c.get('blocked') or [])} |")
    print("\n## Failed subtasks")
    for name, t in tasks.items():
        if t["failed_evals"]:
            print(f"- {name}: " + "; ".join(t["failed_evals"]))
    usage = run / "judge-usage.jsonl"
    if usage.exists():
        calls = [json.loads(line) for line in usage.read_text().splitlines() if line.strip()]
        print(f"\njudge (gpt-5.4 on Bedrock, evaluation cost): {len(calls)} calls, "
              f"{sum(c['input_tokens'] for c in calls) / 1e3:.0f}k in, "
              f"{sum(c['output_tokens'] for c in calls) / 1e3:.1f}k out tokens")


if __name__ == "__main__":
    main()
