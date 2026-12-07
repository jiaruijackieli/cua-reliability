"""Replay only the casefile PLANNER (step 2: drafts, reconcile, review) on the evidence an earlier run harvested, under
different planner settings: no portals, no GPU, Claude on Bedrock only. Used to compare planner cost/quality
variants on identical inputs (11-17 cost work); scoring is scripts/casefile_decide_judge.py.

    cd HealthAdminBench && PYTHONPATH=.:../research:../research/vendor .venv/bin/python \
        ../research/scripts/casefile_decide_replay.py --source ../research/testing_results/casefile-hab-dev20-v2-20261115 \
        --out ../research/testing_results/casefile-decide-replay-20261117 --arm lean \
        [--setting planner_layout=shared --setting evidence_diff=1 --setting draft_model=sonnet] [--tasks emr-easy-2 ...]

Inputs per task come from SOURCE/casefile/<type>/<task>/: the instruction, step cap, harvest steps, harvest log
(action_log, phase harvest) and evidence.json. The planner uses the current prompts (hab_casefile/prompts.py).
Output: OUT/<arm>/<task>.json with the work order, drafts, review issues, every Claude call's usage, and $.
"""
import argparse
import json
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != Path(__file__).resolve().parent]  # scripts/hab_casefile.py
from hab_casefile import agent as A  # noqa: E402
from hab_casefile.llm import Claude  # noqa: E402


def harvest_steps(task_dir: Path) -> int:
    n = 0
    for line in (task_dir / "turns.jsonl").read_text().splitlines():
        t = json.loads(line)
        if t.get("phase") == "harvest" and t.get("results"):
            n += 1
    return n


def replay(task_dir: Path, settings: dict) -> dict:
    c = json.loads((task_dir / "casefile.json").read_text())
    agent = A.CasefileHABAgent(**settings)
    ep = A.Episode.__new__(A.Episode)
    ep.a, ep.instruction, ep.cap = agent, c["instruction"], int(c["step_limit"])
    ep.steps = harvest_steps(task_dir)
    ep.evidence = {str(i): e for i, e in enumerate(json.loads((task_dir / "evidence.json").read_text()))}
    ep.browser = types.SimpleNamespace(log=[e for e in c.get("action_log", []) if e.get("phase") == "harvest"])
    ep.llm, ep.phase_seconds = Claude(agent.model), {}
    ep.open_llm = A.OpenModel(agent.executor_model, agent.executor_base_url) if agent.executor_model else None
    ep.open_planner = agent.planner == "open"
    ep.drafts, ep.review_issues, ep.work_order_before_review = [], [], None
    t0 = time.monotonic()
    ep.decide()
    return {"task_id": c["task_id"], "source": str(task_dir), "settings": settings, "seconds": time.monotonic() - t0,
            "harvest_steps": ep.steps, "evidence_screens": len(ep.evidence), "evidence_chars": len(ep.evidence_text()),
            "work_order": ep.work_order, "drafts": ep.drafts, "review_issues": ep.review_issues,
            "work_order_before_review": ep.work_order_before_review, "usage": ep.llm.totals(),
            "claude_calls": ep.llm.calls}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--arm", required=True)
    ap.add_argument("--setting", action="append", default=[], help="agent setting key=value")
    ap.add_argument("--tasks", nargs="*")
    ap.add_argument("--workers", type=int, default=5)
    args = ap.parse_args()
    settings = dict(s.split("=", 1) for s in args.setting)
    if "drafts" in settings:
        settings["drafts"] = int(settings["drafts"])
    dirs = sorted(p.parent for p in args.source.glob("casefile/*/*/casefile.json"))
    if args.tasks:
        dirs = [d for d in dirs if d.name in set(args.tasks)]
    out = args.out / args.arm
    out.mkdir(parents=True, exist_ok=True)
    (out / "settings.json").write_text(json.dumps({"source": str(args.source), "settings": settings}, indent=1))
    todo = [d for d in dirs if not (out / f"{d.name}.json").exists()]

    def one(d: Path):
        try:
            r = replay(d, settings)
        except Exception as e:  # keep the other tasks going; rerun picks up missing ones
            print(f"[{args.arm}] {d.name} FAILED: {type(e).__name__}: {e}", flush=True)
            return 0.0
        (out / f"{d.name}.json").write_text(json.dumps(r, indent=1, default=str))
        print(f"[{args.arm}] {d.name}: ${r['usage']['usd']:.2f} {r['seconds']:.0f}s "
              f"cache write {r['usage'].get('cache_creation_input_tokens', 0) // 1000}k "
              f"read {r['usage'].get('cache_read_input_tokens', 0) // 1000}k", flush=True)
        return r["usage"]["usd"]

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        spent = sum(pool.map(one, todo))
    print(f"[{args.arm}] {len(todo)} tasks replayed, ${spent:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
