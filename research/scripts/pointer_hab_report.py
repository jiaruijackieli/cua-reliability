"""Report for Pointer / closurefirst runs on HealthAdminBench (hab_pointer.py): the five metrics plus per-task detail,
and a paired comparison when several arms are given.

    python research/scripts/pointer_hab_report.py RUN/pointer/Qwen3.8-27B [RUN/closurefirst/Qwen3.8-27B ...]

Score = HAB's points / max points (partial credit, 0-1); solved = score 1 (every subtask passed: HAB's task success).
GPU $ = run wall-clock (started-at.txt .. finished-at.txt) x host $/h / scored tasks of every arm in the run. Claude $ =
gate + planner at first-party Sonnet 5.5 rates (Bedrock bills separately: an estimate). The gpt-5.4 judge (Bedrock) is
evaluation, not agent cost: its tokens are listed on their own (RUN/judge-usage*.jsonl).

Detection (HAB, both arms): an episode is flagged when the agent itself signalled a problem: FAIL, a plan revision
(update/add/delete milestone, except closurefirst's case-file updates, which only append the facts read), or a typing
action while a checkpoint milestone is current (a repair found by a checkpoint). Recovery = solved share of flagged.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pointer_report import gpu_dollars_per_task, load_arm, row, table  # noqa: E402

REVISION_TOOLS = ("update_milestone", "add_milestone", "delete_milestone")
REPAIR_TOOLS = ("type",)


def signals(p: dict) -> dict:
    calls = p.get("executor_tool_calls") or []
    case_files = revisions = repairs = 0
    for c in calls:
        if c["tool"] in REVISION_TOOLS:
            if c["tool"] == "update_milestone" and "Case file:" in (c.get("input") or ""):
                case_files += 1
            else:
                revisions += 1
        if c["tool"] in REPAIR_TOOLS and c.get("checkpoint"):
            repairs += 1
    if not calls:  # runs before the call log (11-12): tool counts only
        revisions = sum((p.get("tool_counts") or {}).get(k, 0) for k in REVISION_TOOLS)
    return {"case_files": case_files, "revisions": revisions, "checkpoint_repairs": repairs}


def load(root: Path) -> dict:
    tasks = load_arm(str(root))
    for d in root.glob("*/*"):
        if d.name in tasks and (d / "pointer.json").exists():
            p = json.loads((d / "pointer.json").read_text())
            s = signals(p)
            tasks[d.name].update(s)
            tasks[d.name]["flagged"] = bool(tasks[d.name]["final"] == "FAIL" or s["revisions"] or
                                            s["checkpoint_repairs"])
    return tasks


def task_table(root: Path, tasks: dict) -> str:
    head = ["task", "score", "passed", "subtasks", "steps", "cap", "min", "end", "stopped_by", "milestones",
            "checkpoints", "case files", "revisions", "chk repairs", "js", "unknown"]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for d in sorted(p for p in root.glob("*/*") if (p / "pointer.json").exists()):
        p = json.loads((d / "pointer.json").read_text())
        hab = json.loads((d / "hab_result.json").read_text()) if (d / "hab_result.json").exists() else {}
        hr = hab.get("run") or {}
        evals = hr.get("eval_results") or []
        t = tasks.get(d.name, {})
        tc = p.get("tool_counts") or {}
        plan = p.get("plan") or {}
        ms = [m.get("description", "") for m in plan.get("milestones") or []]
        score = t.get("score")
        out.append(
            f"| {d.name} | {'-' if score is None else f'{score:.3f}'} | {hr.get('passed', '-')} | "
            f"{sum(1 for e in evals if e.get('success'))}/{len(evals)} | {p.get('steps')} | {p.get('step_limit')} | "
            f"{(p.get('seconds') or 0) / 60:.0f} | {(p.get('decision') or {}).get('action', '-')} | "
            f"{p.get('stopped_by')} | {len(ms)} | {sum(m.startswith('Checkpoint:') for m in ms)} | "
            f"{t.get('case_files', 0)} | {t.get('revisions', 0)} | {t.get('checkpoint_repairs', 0)} | "
            f"{tc.get('chrome_cdp', 0)} | {len(p.get('unknown_tools') or [])} |")
    return "\n".join(out)


def paired(arms: list) -> str:
    (na, ta), (nb, tb) = arms[0], arms[1]
    common = sorted(set(ta) & set(tb))
    if not common:
        return ""
    lines = [f"## Paired: {nb} vs {na} ({len(common)} tasks)", "",
             f"| task | {na} | {nb} | diff |", "|---|---|---|---|"]
    b_only = a_only = 0
    for k in common:
        sa, sb = ta[k]["score"] or 0, tb[k]["score"] or 0
        a_only += sa >= 1 > sb
        b_only += sb >= 1 > sa
        lines.append(f"| {k} | {sa:.3f} | {sb:.3f} | {sb - sa:+.3f} |")
    from math import comb
    n = a_only + b_only
    p = min(1.0, 2 * sum(comb(n, i) for i in range(min(a_only, b_only) + 1)) / 2 ** n) if n else 1.0
    lines += ["", f"solved only by {nb}: {b_only}, only by {na}: {a_only} (exact McNemar p = {p:.3f}); mean score "
              f"{100 * sum((tb[k]['score'] or 0) for k in common) / len(common):.1f}% vs "
              f"{100 * sum((ta[k]['score'] or 0) for k in common) / len(common):.1f}%"]
    return "\n".join(lines)


def main():
    roots = [Path(a) for a in sys.argv[1:]]
    run = roots[0].parents[1]
    arms = [(r.parent.name, load(r)) for r in roots]
    config = json.loads((roots[0] / "config.json").read_text()) if (roots[0] / "config.json").exists() else {}
    print(f"# {' vs '.join(n for n, _ in arms)} on {config.get('benchmark', 'HealthAdminBench')}, "
          f"{', '.join(f'{len(t)} {n}' for n, t in arms)} tasks scored\n")
    for r in roots:
        c = json.loads((r / "config.json").read_text()) if (r / "config.json").exists() else {}
        print(f"- {r.parent.name}: executor {c.get('model')}, gate/planner {c.get('claude_model')} (gate "
              f"{c.get('gate_effort')}, planner {c.get('planner_effort')}), benchmark date line "
              f"{c.get('benchmark_date', False)}, prompt {c.get('prompt_mode')}, observation {c.get('observation_mode')}, "
              f"step cap HAB per task, wall limit {c.get('task_timeout_min')} min, judge {c.get('judge')}, "
              f"{c.get('num_envs')} tasks in parallel")
    print()
    print(table([row(n, t, gpu_dollars_per_task(str(r))) for (n, t), r in zip(arms, roots)]) + "\n")
    for (n, t), r in zip(arms, roots):
        print(f"## {n}\n\n{task_table(r, t)}\n")
    if len(arms) > 1:
        print(paired(arms) + "\n")
    for usage in sorted(run.glob("judge-usage*.jsonl")):
        calls = [json.loads(line) for line in usage.read_text().splitlines() if line.strip()]
        print(f"judge (gpt-5.4 on Bedrock, {usage.name}): {len(calls)} calls, "
              f"{sum(c['input_tokens'] for c in calls) / 1e3:.0f}k in, "
              f"{sum(c['output_tokens'] for c in calls) / 1e3:.1f}k out tokens (incl. smoke checks)")
    print("\ndetection: share of failed/partial episodes the agent flagged itself (FAIL, a plan revision other than a "
          "case-file update, or typing during a checkpoint); recovery: solved share of flagged episodes. "
          "js = chrome_cdp (page JavaScript) calls.")


if __name__ == "__main__":
    main()
