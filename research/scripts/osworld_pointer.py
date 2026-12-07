"""Pointer's harness (feasibility gate + milestone planner on Claude, one all-tools executor) on OSWorld with an
open-model executor. Port of https://www.pointer.ai/blog/sota; see research/pointer_harness.

--planning closurefirst is the closurefirst arm: the same harness with Pointer's planner replaced by constraint
closure planning (pointer_harness/closure_planner.py); results go to RESULT_DIR/closurefirst instead of /pointer.

Tasks run through osworld_baseline.py's task runner (VM setup, desktop tags, timeouts, status.json), with
PointerAgent in place of the UI-Mate agent, so the step limit and environment match the baseline and closure arms.

    PY=~/OSWorld/.venv/bin/python
    $PY ~/research/scripts/osworld_pointer.py --smoke --model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 --result-dir OUT
    $PY ~/research/scripts/osworld_pointer.py --model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 \
        --result-dir ~/OSWorld/results/RUN --num-envs 5 --task-ids ...
    # or several hosts sharing one queue (task_queue.py): add --queue ubuntu@IP:DIR --queue-host B instead of --task-ids

Results: RESULT_DIR/<pointer|closurefirst>/<model>/<domain>/<task>/ (result.txt, traj.jsonl, pointer.json, status.json).
"""
import argparse
import concurrent.futures
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "research"), str(ROOT / "research/vendor"), str(ROOT / "OSWorld")]

import osworld_baseline  # noqa: E402
import task_queue  # noqa: E402

CLAUDE_MODEL = "global.anthropic.claude-sonnet-5-5"  # gate + planner (upstream: Claude Sonnet 4.6)


def make_agent(args):
    from pointer_harness.agent import PointerAgent
    return PointerAgent(args.model, args.base_url, claude_model=args.claude_model, gate_effort=args.gate_effort,
                        planner_effort=args.planner_effort, use_gate=not args.no_gate, max_tokens=args.max_tokens,
                        inner_budget=args.inner_budget, context_tokens=args.context_tokens,
                        planning=getattr(args, "planning", "pointer"), plan_view=getattr(args, "plan_view", None),
                        closure_options={"graph_samples": getattr(args, "graph_samples", 1),
                                         "graph_review": getattr(args, "graph_review", False),
                                         "rule": getattr(args, "closure_rule", "exact"),
                                         "graph_derived": not getattr(args, "no_graph_derived", False)})


def one_task(args_dict, domain, task_id):
    # Runs in a spawned worker: point the baseline's task runner at the Pointer agent there
    osworld_baseline.make_agent = make_agent
    return osworld_baseline.one_task(args_dict, domain, task_id)


def archive_attempt(args, domain, task_id):
    # Same layout as run_closure_shard.sh's retry pass: RUN/_infrastructure_attempts/<arm>/<task>/<ns>
    run = Path(args.result_dir).parent
    arm = getattr(args, "planning", "pointer")
    dest = run / "_infrastructure_attempts" / arm / task_id / str(time.time_ns())
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(Path(args.result_dir) / args.model / domain / task_id), dest)
    with open(run / "infrastructure-retries.log", "a") as f:
        f.write(f"Retrying setup error: {arm} {task_id}\n")


def run_queue(args, pool, client, on_result):
    """Claim the next task whenever a desktop is free (at most --num-envs at once) until the queue is empty. An
    infrastructure error is retried once here, in the freed slot, so a claimed task never goes back to the queue."""
    running, empty = {}, False
    while True:
        while not empty and len(running) < args.num_envs:
            try:
                task = client.claim()
            except Exception as exc:  # queue host gone: finish what is running, claim nothing more
                print(f"Stopped claiming: {exc}", flush=True)
                task = None
            if task is None:
                empty = True
                break
            if osworld_baseline.proxy_task(*task):  # never run (no residential proxy)
                print(f"Skipping proxy-tagged task {task[1]}", flush=True)
                continue
            print(f"{getattr(args, 'planning', 'pointer')}/{args.model}: claimed {task[1]}", flush=True)
            running[pool.submit(one_task, vars(args), *task)] = (*task, 1)
        if not running:
            return
        done, _ = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
        for f in done:
            domain, task_id, attempt = running.pop(f)
            result = f.result()
            if result["status"] != "evaluated" and attempt == 1:
                archive_attempt(args, domain, task_id)
                running[pool.submit(one_task, vars(args), domain, task_id)] = (domain, task_id, 2)
                continue
            on_result(result)


def smoke(args):
    """Endpoint checks: the executor clicks a drawn button through Pointer's `click` tool, the gate's web
    search answers, and the Claude planner (Pointer's, or the closure planner) returns milestones for a toy task."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    from agents.ui_mate_agent import process_image
    from pointer.knowledge import KnowledgeBank
    from pointer.types import AgentState, Milestone, Plan
    from pointer_harness.claude_agents import Planner
    from pointer_harness.closure_planner import ClosurePlanner
    img = Image.new("RGB", (1920, 1080), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((800, 400, 1120, 600), fill="blue")
    draw.text((880, 480), "CLICK ME", fill="white", font_size=32)
    buf = BytesIO()
    img.save(buf, format="PNG")
    agent = make_agent(args)
    instruction = "Click the blue CLICK ME button. Do not call done yet."
    state = AgentState(plan=Plan(instruction, [Milestone("The blue CLICK ME button has been clicked.")]))
    action, _ = agent.executor.run(instruction, state, process_image(buf.getvalue()))
    assert isinstance(action, str) and "pyautogui.click(" in action, (action, agent.executor.last_response)
    x, y = (int(v.split("=")[1]) for v in action.split("pyautogui.click(")[1].split(",")[:2])
    assert 800 <= x <= 1120 and 400 <= y <= 600, action
    if not args.no_gate:  # the gate's web_search / web_fetch (Parallel API; key in OSWorld/.env)
        from pointer.tools import web_search
        found = web_search("VLC media player video adjustments documentation", 1)
        assert not found.error and found.output.strip() not in ("", "[]"), found.error or found.output
    if args.planning == "closurefirst":
        planner = ClosurePlanner(KnowledgeBank(), args.claude_model, args.planner_effort, args.graph_samples,
                                 args.graph_review, args.closure_rule, not args.no_graph_derived)
    else:
        planner = Planner(KnowledgeBank(), args.claude_model, args.planner_effort)
    plan = planner.run("In the open LibreOffice Calc sheet, put 5 in cell A1, then save the file as total.xlsx.",
                       buf.getvalue())
    assert plan.milestones and not plan.milestones[0].description.startswith("Complete the task"), plan.format()
    if args.planning == "closurefirst":
        assert planner.info.get("graph", {}).get("constraints"), planner.info
        assert any(m.description.startswith("Checkpoint:") for m in plan.milestones), plan.format()
    out = Path(args.result_dir) / args.model
    osworld_baseline.write_json(out / f"{args.planning}-smoke.json", {
        "passed": True, "action": action, "response": agent.executor.last_response, "plan": plan.to_dict(),
        "executor_calls": agent.executor.stats, "planner_usage": planner.usage_totals(),
        "closure_plan": getattr(planner, "info", None)})
    print(f"{args.planning} smoke test passed: click ({x}, {y}) in {len(agent.executor.stats)} executor call(s); "
          f"{len(plan.milestones)} milestones", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True, help="executor model served at --base-url")
    p.add_argument("--base-url", required=True)
    p.add_argument("--result-dir", required=True)
    p.add_argument("--claude-model", default=CLAUDE_MODEL, help="Bedrock id for the feasibility gate and planner")
    p.add_argument("--gate-effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--planner-effort", default=None, choices=["low", "medium", "high", "xhigh", "max"],
                   help="default max for pointer (upstream), high for closurefirst: at max, Sonnet 5.5 thinks past "
                        "32k tokens without writing the closure planner's JSON (no submit tool ends its turn)")
    p.add_argument("--no-gate", action="store_true", help="ablation: skip the feasibility gate")
    p.add_argument("--planning", default="pointer", choices=["pointer", "closurefirst"],
                   help="planning module: Pointer's milestone planner (pointer arm) or constraint closure planning "
                        "(closurefirst arm); everything else is the same")
    p.add_argument("--plan-view", choices=["full", "current"], default=None,
                   help="what the executor sees of the plan: full (every milestone) or current (the current one + "
                        "case file); default full for pointer, current for closurefirst (11-26)")
    p.add_argument("--graph-samples", type=int, default=1, help="closurefirst: sample the graph N times, union of D")
    p.add_argument("--graph-review", action="store_true", help="closurefirst: extra pass that adds missing D edges")
    p.add_argument("--closure-rule", default="exact",
                   help="closurefirst: ordering rule (exact = optimum, ties toward the planner order; or ratio_ls ...)")
    p.add_argument("--no-graph-derived", action="store_true",
                   help="closurefirst ablation: no derived-constraint propagation in graph generation")
    p.add_argument("--inner-budget", type=int, default=20, help="executor LLM turns per environment step")
    p.add_argument("--context-tokens", type=int, default=131072, help="executor context window (vLLM max-model-len)")
    p.add_argument("--num-envs", type=int, default=3)
    p.add_argument("--max-steps", type=int, default=50)
    p.add_argument("--max-tokens", type=int, default=16384)
    p.add_argument("--task-timeout-min", type=int, default=90)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--task-ids", nargs="+", help="Run only these tasks from the pilot_multi30 set")
    p.add_argument("--queue", help="claim tasks from a shared task_queue.py queue: DIR or user@ip:DIR")
    p.add_argument("--queue-host", help="this host's name in the queue's claim log")
    args = p.parse_args()
    if args.planner_effort is None:
        args.planner_effort = "high" if args.planning == "closurefirst" else "max"
    if args.queue and (args.task_ids or not args.queue_host):
        p.error("--queue needs --queue-host and replaces --task-ids")
    args.sleep_after_execution = 1.0
    args.action_space = "pyautogui"
    args.observation_type = "screenshot"
    args.provider_name = "aws"
    if args.smoke:
        smoke(args)
        return
    args.result_dir = os.path.join(args.result_dir, args.planning)
    os.environ.setdefault("BASELINE_EXPERIMENT", args.planning)  # desktop tag for cleanup
    meta_path = ROOT / "OSWorld/evaluation_examples/pilot_multi30.json"
    meta = json.loads(meta_path.read_text())
    tasks = [(d, t) for d, ids in meta.items() for t in ids]
    if args.task_ids:
        domains = {t: d for d, t in tasks}
        assert set(args.task_ids) <= set(domains), args.task_ids
        tasks = [(domains[t], t) for t in args.task_ids]
    tasks = osworld_baseline.drop_proxy_tasks(tasks)
    files = ["research/scripts/osworld_baseline.py", "research/scripts/osworld_pointer.py",
             "research/scripts/task_queue.py"] + [
        f"research/pointer_harness/{f}" for f in ("agent.py", "executor.py", "claude_agents.py", "closure_planner.py",
                                                  "gui.py", "vm.py", "plan_view.py")] + [
        f"research/vendor/pointer/{f}" for f in ("prompts.py", "tools.py", "types.py", "utils.py", "knowledge.py")]
    if args.planning == "closurefirst":
        files += [f"research/constraint_closure/{f}" for f in ("planner.py", "closure.py", "optimizer.py", "graph.py",
                                                                "prompts.py")]
    osworld_baseline.write_json(Path(args.result_dir) / args.model / "config.json", {
        **vars(args), "proxy_tasks": "skipped", "policy": args.planning, "task_sha256": hashlib.sha256(meta_path.read_bytes()).hexdigest(),
        "agent": "Pointer harness port: Claude feasibility gate + planner, open-model all-tools executor" + (
            "; planner = constraint closure planning (graph + ClosureFirst schedule as milestones)"
            if args.planning == "closurefirst" else ""),
        "upstream": "github.com/Pointer-so/OSWorld@1c4c9f23374dfcfa5f00a2f0941ba793571799ec", "thinking": True,
        "temperature": 0.6, "top_p": 0.95, "images_to_keep": 5, "enable_proxy": False, "verifier": False,
        "experiment_tag": os.environ["BASELINE_EXPERIMENT"],
        "sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}})
    results = []

    def on_result(result):
        results.append(result)
        osworld_baseline.write_json(Path(args.result_dir) / args.model / "progress.json", results)
        total = "?" if args.queue else len(tasks)
        print(f"{args.planning}/{args.model}: {len(results)}/{total} {result['task_id']} {result['status']} "
              f"score={result['score']}", flush=True)
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.num_envs,
            mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        if args.queue:
            run_queue(args, pool, task_queue.Client(args.queue, args.queue_host), on_result)
        else:
            futures = [pool.submit(one_task, vars(args), d, t) for d, t in tasks]
            for f in concurrent.futures.as_completed(futures):
                on_result(f.result())
    errors = sum(r["status"] != "evaluated" for r in results)
    print(f"Completed {args.planning}/{args.model}: {len(results) - errors}/{len(results) if args.queue else len(tasks)} "
          f"evaluated, {errors} infrastructure errors", flush=True)
    if errors:
        sys.exit(2)


if __name__ == "__main__":
    main()
