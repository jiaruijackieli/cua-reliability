"""LEGACY (before 2026-11-02): the old closurefirst arm, ClosureMixin on the UI-Mate baseline harness. The
closurefirst arm now runs on the Pointer harness with a closure planning module (osworld_pointer.py --planning
closurefirst, see pointer_harness/closure_planner.py); run_closure_shard.sh no longer calls this script. Kept to
reproduce the earlier closurefirst results.

Constraint Closure Planning on OSWorld with an open model, controlled against the open-model baseline.

Each task runs through osworld_baseline.py's own task runner and agent (UI-Mate harness, prompt, syntax
example, format repairs, sampling settings, VM setup), with ClosureMixin added on top. So a closure run
differs from the baseline run of the same model only by the planner, ledger and gates. The baseline
directory is policy `none`.

    PY=~/OSWorld/.venv/bin/python
    $PY ~/research/scripts/osworld_closure.py --smoke --model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 --result-dir OUT
    $PY ~/research/scripts/osworld_closure.py --policy closurefirst --model Qwen3.8-27B \
        --base-url http://127.0.0.1:8000/v1 --result-dir ~/OSWorld/results/closure-RUN --num-envs 8

Results: RESULT_DIR/<policy>/<model>/<domain>/<task>/ (result.txt, traj.jsonl, closure.json, status.json).
Compare: python research/scripts/closure_report.py BASELINE_DIR/<model> RESULT_DIR/*/<model>
"""
import argparse
import concurrent.futures
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "research"), str(ROOT / "research/vendor"), str(ROOT / "OSWorld")]

import osworld_baseline  # noqa: E402

POLICIES = ["closurefirst"]
# one_task swaps osworld_baseline.make_agent for make_agent below, so keep the original to wrap
baseline_make_agent = osworld_baseline.make_agent
GRAPH_MODEL = "global.anthropic.claude-sonnet-5-5"  # planner + graph generator for every closure run (Bedrock id)


def make_agent(args):
    from constraint_closure.open_agent import ClosureMixin
    agent = baseline_make_agent(args)
    # Add the closure layer to the baseline's own agent class, leaving its harness untouched
    agent.__class__ = type("ClosureBaselineAgent", (ClosureMixin, type(agent)), {})
    agent.setup_closure(args.policy, args.closure_rule, not args.no_closure_reopen,
                        args.planner_model, args.planner_base_url, not args.no_planner_thinking,
                        args.graph_samples, args.graph_review,
                        planner_provider=args.planner_provider, planner_effort=args.planner_effort)
    return agent


def one_task(args_dict, domain, task_id):
    # Runs in a spawned worker: point the baseline's task runner at the closure agent there
    osworld_baseline.make_agent = make_agent
    return osworld_baseline.one_task(args_dict, domain, task_id)


def smoke(args):
    """Endpoint check for the closure layer: plan a toy task and parse a ledger call."""
    from io import BytesIO
    from PIL import Image
    from constraint_closure.open_agent import extract_ledger_calls
    from constraint_closure.planner import plan_task
    buf = BytesIO()
    Image.new("RGB", (1920, 1080), "white").save(buf, format="PNG")
    agent = make_agent(args)
    graph, info = plan_task(agent._make_planner_client(), agent.planner_model,
                            "In the open LibreOffice Calc sheet, put 5 in cell A1, then save the file as total.xlsx.",
                            retries=3, log=print)
    assert graph.constraints and graph.actions, info
    calls = extract_ledger_calls("<tool_call>\n<function=closure_ledger>\n<parameter=op>\nverify\n</parameter>\n"
                                 "<parameter=passed>\nfalse\n</parameter>\n</function>\n</tool_call>")
    assert calls == [{"op": "verify", "passed": False}], calls
    out = Path(args.result_dir) / args.model
    osworld_baseline.write_json(out / "closure-smoke.json", {"passed": True, "graph": graph.to_dict(), "info": info})
    print(f"Closure planning smoke test passed: {len(graph.constraints)} constraints, {len(graph.actions)} actions, "
          f"{info['planner_seconds'] + info['graph_seconds']:.0f}s", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--result-dir", required=True)
    p.add_argument("--policy", default="closurefirst", choices=POLICIES)
    p.add_argument("--closure-rule", default="ratio_ls")
    p.add_argument("--no-closure-reopen", action="store_true",
                   help="ablation: keep verifications after later actions change the constraint")
    p.add_argument("--planner-model", default=None,
                   help=f"model for planning (default {GRAPH_MODEL}; with --planner-provider openai, --model)")
    p.add_argument("--planner-base-url", default=None, help="endpoint for planning (default --base-url)")
    p.add_argument("--no-planner-thinking", action="store_true")
    p.add_argument("--planner-provider", default="bedrock", choices=["openai", "bedrock", "anthropic", "vertex"],
                   help="Claude provider for the planner (default bedrock); openai = plan with the vLLM endpoint")
    p.add_argument("--planner-effort", default="high", choices=["low", "medium", "high", "xhigh", "max"],
                   help="effort for Claude planners (ignored for openai)")
    p.add_argument("--graph-samples", type=int, default=1, help="sample the dependency graph N times, union of D")
    p.add_argument("--graph-review", action="store_true", help="extra pass that adds missing D edges")
    p.add_argument("--num-envs", type=int, default=3)
    p.add_argument("--max-steps", type=int, default=50)
    p.add_argument("--max-tokens", type=int, default=16384)
    p.add_argument("--task-timeout-min", type=int, default=90)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--task-ids", nargs="+", help="Run only these tasks from the pilot_multi30 set")
    args = p.parse_args()
    if args.planner_model is None and args.planner_provider != "openai":
        args.planner_model = GRAPH_MODEL
    args.sleep_after_execution = 1.0
    args.action_space = "pyautogui"
    args.observation_type = "screenshot"
    args.provider_name = "aws"
    if args.smoke:
        smoke(args)
        return
    args.result_dir = os.path.join(args.result_dir, args.policy)
    os.environ.setdefault("BASELINE_EXPERIMENT", f"closure-{args.policy}")  # desktop tag for cleanup
    meta_path = ROOT / "OSWorld/evaluation_examples/pilot_multi30.json"
    meta = json.loads(meta_path.read_text())
    tasks = [(d, t) for d, ids in meta.items() for t in ids]
    if args.task_ids:
        domains = {t: d for d, t in tasks}
        assert set(args.task_ids) <= set(domains), args.task_ids
        tasks = [(domains[t], t) for t in args.task_ids]
    tasks = osworld_baseline.drop_proxy_tasks(tasks)
    files = ["research/scripts/osworld_baseline.py", "research/scripts/osworld_closure.py",
             "research/vendor/agents/ui_mate_agent.py"] + [
        f"research/constraint_closure/{f}" for f in ("open_agent.py", "prompts.py", "planner.py", "closure.py",
                                                     "optimizer.py", "graph.py")]
    osworld_baseline.write_json(Path(args.result_dir) / args.model / "config.json", {
        **vars(args), "proxy_tasks": "skipped", "task_sha256": hashlib.sha256(meta_path.read_bytes()).hexdigest(),
        "agent": "osworld_baseline.py agent (UI-Mate harness) + ClosureMixin", "thinking": True,
        "temperature": 0.6, "top_p": 0.95, "seed": 42, "images_to_keep": 5, "enable_proxy": False,
        "format_retries": osworld_baseline.FORMAT_RETRIES,
        "experiment_tag": os.environ["BASELINE_EXPERIMENT"],
        "sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}})
    results = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.num_envs,
            mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        futures = [pool.submit(one_task, vars(args), d, t) for d, t in tasks]
        for f in concurrent.futures.as_completed(futures):
            result = f.result()
            results.append(result)
            osworld_baseline.write_json(Path(args.result_dir) / args.model / "progress.json", results)
            print(f"{args.policy}/{args.model}: {len(results)}/{len(tasks)} {result['task_id']} {result['status']} "
                  f"score={result['score']}", flush=True)
    errors = sum(r["status"] != "evaluated" for r in results)
    print(f"Completed {args.policy}/{args.model}: {len(results) - errors}/{len(tasks)} evaluated, "
          f"{errors} infrastructure errors", flush=True)
    if errors:
        sys.exit(2)


if __name__ == "__main__":
    main()
