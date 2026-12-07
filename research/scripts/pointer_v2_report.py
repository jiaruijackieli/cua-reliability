"""Report for a Pointer run on OSWorld 2.x (osworld_v2_pointer.py): pointer_report.py's five metrics, plus V2's
inline checkpoint scores.

    python research/scripts/pointer_v2_report.py RUN/pointer/Qwen3.8-27B

Score at step N = result_step_N.txt if the episode was still running at step N, else the final score (the episode
ended earlier, so its state at N is its final state). V2 scores are partial credit (checkpoint fractions).
"""
import json
import sys
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pointer_report import gpu_dollars_per_task, load_arm, row, table  # noqa: E402


def score_at(task_dir, step, final, steps):
    f = task_dir / f"result_step_{step}.txt"
    if f.exists():
        return float(f.read_text().strip())
    return final if steps < step else None  # None: reached step N but its checkpoint eval failed or was skipped


def main():
    root = Path(sys.argv[1])
    tasks = load_arm(root)
    dirs = {d.name: d for d in root.glob("*/*") if (d / "result.txt").exists()}
    config = json.loads((root / "config.json").read_text()) if (root / "config.json").exists() else {}
    marks = [int(s) for s in str(config.get("checkpoint_steps") or "").split(",") if s.strip()]
    policy = config.get("policy", "pointer")
    print(f"# {policy} on OSWorld 2.x ({config.get('release')}), {len(tasks)} tasks evaluated\n")
    print(f"executor {config.get('model')}, gate/planner {config.get('claude_model')}, max steps "
          f"{config.get('max_steps')}, checkpoints {marks}, task wall-time limit {config.get('task_timeout_min')} min, "
          f"judge {config.get('eval_model')}\n")
    print(table([row(policy, tasks, gpu_dollars_per_task(str(root)))]) + "\n")
    head = ["task", *[f"@{m}" for m in marks], "final", "steps", "min", "end", "stopped_by", "gate", "milestones"]
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    at = {m: [] for m in marks}
    for tid in sorted(tasks):
        t, d = tasks[tid], dirs.get(tid)
        status = json.loads((d / "status.json").read_text()) if d and (d / "status.json").exists() else {}
        p = t.get("pointer") or {}
        cells = []
        for m in marks:
            s = score_at(d, m, t["score"], t["steps"]) if d else None
            if s is not None:
                at[m].append(s)
            cells.append("-" if s is None else f"{s:.3f}")
        gate = (p.get("gate") or {}).get("infeasible")
        plan = p.get("final_plan") or p.get("plan") or {}
        print(f"| {tid} | " + " | ".join(cells) + f" | {t['score'] if t['score'] is not None else '-'} | {t['steps']} | "
              f"{(t['seconds'] or 0) / 60:.0f} | {t['final']} | {status.get('stopped_by', '')} | "
              f"{'infeasible' if gate else 'feasible' if gate is False else '-'} | {len(plan.get('milestones') or [])} |")
    scored = [t["score"] for t in tasks.values() if t["score"] is not None]
    summary = [f"@{m}: {100 * mean(v):.1f}% (n={len(v)})" for m, v in at.items() if v]
    print(f"\nmean score by step: {', '.join(summary + [f'final: {100 * mean(scored):.1f}%' if scored else ''])}")


if __name__ == "__main__":
    main()
