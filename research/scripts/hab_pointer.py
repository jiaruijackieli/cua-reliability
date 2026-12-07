"""Run the Pointer, closurefirst or observer arm on HealthAdminBench tasks, N at a time (one HAB process + Chromium
per task).

    python research/scripts/hab_pointer.py --model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 \
        --result-dir RUN --num-envs 8 [--planning pointer|closurefirst|observer|observer-both|observer-lead] [--benchmark-date] \
        [--observer-url http://127.0.0.1:8001/v1 --observer-model UI-Mate-9B] \
        [--tasks-file research/hab_pointer10.json] [--check]

--planning observer = the pointer arm with observing split from thinking (hab_pointer/observer_agent.py): the
executor model gets only text, from a GUI observer model (UI-Mate-9B on --observer-url) that reports the screen,
answers questions about it and grounds the executor's element descriptions to coordinates. Planner effort max and
plan view full, as pointer. --check with observer also screenshots a portal page and runs one observer report and
one grounding call.

--planning closurefirst = the same agent with constraint closure planning (hab_pointer/closure.py) as the planner,
planner effort high by default (as on OSWorld). --benchmark-date adds HAB's benchmark-date line to the instruction
(all roles see it; HAB's own agents get it), off by default as in the 11-12 pointer run.

Each task runs research/hab_pointer/run_task.py (HAB's run_benchmark.py with the Bedrock gpt-5.4 judge) with
prompt mode general and observation screenshot_only (HAB's main setting), HAB's per-task step cap, one HAB retry for
a crashed attempt. Pointer's per-task records go to RUN/pointer/MODEL/<type>/<task>/ (pointer.json, status.json,
traj.jsonl, step PNGs); after HAB scores a task, its score (points / max, 0-1) is written there as result.txt and
HAB's run record as hab_result.json, the layout pointer_report.py reads (RUN/<planning>/MODEL/...). Longest step cap first.
--check: import the agent, build every task's instruction and tool set, and check the portal URL; no episode.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HAB = Path(os.environ.get("HAB_ROOT") or ROOT / "HealthAdminBench")
TYPES = {"emr": "prior_auth", "denial": "appeals_denials", "fax": "dme"}
# arm -> (agent module, agent name, planning); observer = pointer with a text-only thinker + GUI observer model
ARMS = {"pointer": ("hab_pointer.agent", "pointer", "pointer"),
        "closurefirst": ("hab_pointer.agent", "pointer", "closurefirst"),
        "observer": ("hab_pointer.observer_agent", "pointer-observer", "pointer"),
        # observer-both: the pointer executor (screenshot, own coordinates, page JS) + the observer's report (11-29)
        "observer-both": ("hab_pointer.observer_agent", "pointer-observer", "pointer"),
        # observer-lead: as observer-both, but the executor reads the page from the observer's report and uses the
        # screenshot only to aim; newest screenshot only, no page JS (11-29)
        "observer-lead": ("hab_pointer.observer_agent", "pointer-observer", "pointer")}
EXECUTOR_VIEW = {"observer": "text", "observer-both": "both", "observer-lead": "lead"}


def hab_env(args, out: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(HAB), str(ROOT / "research"), str(ROOT / "research/vendor")])
    env["HAB_ROOT"] = str(HAB)
    env["POINTER_HAB_OUT"] = str(arm_dir(args, out))
    env["HAB_JUDGE_USAGE_FILE"] = str(out / ("judge-usage.jsonl" if args.planning == "pointer"
                                             else f"judge-usage-{args.planning}.jsonl"))
    env.setdefault("AWS_REGION", "us-east-1")
    return env


def arm_dir(args, out: Path) -> Path:
    return out / args.planning / args.model


def command(args, task: str, out: Path) -> list:
    module, agent, planning = ARMS[args.planning]
    cmd = [str(HAB / ".venv/bin/python"), str(ROOT / "research/hab_pointer/run_task.py"),
           "--agent-module", module, "--agent", agent, "--model", args.model,
           "--run-label", f"{args.planning}-{args.model}",
           "--agent-setting", f'planning="{planning}"',
           "--agent-setting", f'plan_view="{args.plan_view}"',
           "--agent-setting", f'closure_graph="{args.closure_graph}"',
           "--agent-setting", f'result_checks="{args.result_checks}"',
           "--agent-setting", f"base_url={args.base_url}",
           "--agent-setting", f'gate_effort="{args.gate_effort}"',
           "--agent-setting", f'planner_effort="{args.planner_effort}"',
           "--agent-setting", f"wall_minutes={args.task_timeout_min}",
           "--agent-setting", f"benchmark_date={'true' if args.benchmark_date else 'false'}",
           "-p", "general", "-o", "screenshot_only", "-a", "coordinate", "--max-retries", str(args.max_retries),
           "--url", args.url, "--tasks", task, "--output", str(out / "hab")]
    if args.planning in EXECUTOR_VIEW:
        cmd += ["--agent-setting", f"observer_url={args.observer_url}",
                "--agent-setting", f'observer_model="{args.observer_model}"',
                "--agent-setting", f'executor_view="{EXECUTOR_VIEW[args.planning]}"']
    if getattr(args, "context_tokens", None):
        cmd += ["--agent-setting", f"context_tokens={args.context_tokens}"]
    if args.max_steps:
        cmd += ["--max-steps", str(args.max_steps)]
    return cmd


def collect(args, task: str, out: Path) -> dict:
    """HAB's statistics for one task -> result.txt + hab_result.json next to pointer.json."""
    tid = Path(task).stem
    kind = TYPES[tid.split("-", 1)[0]]
    stats = list((out / "hab").glob(f"{args.planning}-{args.model}/screenshot_only/general/v3/{kind}/{tid}/"
                                    "statistics.json"))
    dest = arm_dir(args, out) / kind / tid
    dest.mkdir(parents=True, exist_ok=True)
    if not stats:
        return {"task": tid, "score": None, "error": "no statistics.json"}
    s = json.loads(stats[0].read_text())
    runs = s.get("run_results") or []
    record = {"task": tid, "kind": kind, "mean_score": s.get("mean_score"), "num_excluded": s.get("num_excluded"),
              "run": runs[0] if runs else None}
    (dest / "hab_result.json").write_text(json.dumps(record, indent=2, default=str))
    if runs and runs[0].get("percentage") is not None:
        score = float(runs[0]["percentage"]) / 100
        (dest / "result.txt").write_text(f"{score}\n")
        record["score"] = score
    return record


def check_observer(args) -> int:
    """The GUI observer on a real portal page: one report and one grounding call (Playwright screenshot)."""
    from agents.ui_mate_agent import process_image
    from hab_pointer.observer import GUIObserver, check_describe
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(args.url.rstrip("/") + "/emr/dme", wait_until="networkidle")
        shot = process_image(page.screenshot(type="png"))
        browser.close()
    obs = GUIObserver(args.observer_model, args.observer_url)
    report = obs.describe(shot)
    missing = check_describe(report, False)
    print(f"observer report ({len(report)} chars, missing {missing}):\n{report[:1500]}")
    controls = [ln for ln in report.split("CONTROLS:", 1)[-1].splitlines() if ln.strip().startswith("[")]
    target = controls[0].strip() if controls else "the first link on the page"
    loc = obs.locate(shot, target)
    print(f"observer locate {target!r} -> {loc.coordinate} ({loc.note[:200]})")
    print("observer usage", obs.usage_totals())
    return 0 if report and not missing and loc.coordinate else 1


def check(args, closure: bool = False, observer: bool = False) -> int:
    sys.path[:0] = [str(HAB), str(ROOT / "research"), str(ROOT / "research/vendor")]
    os.chdir(HAB)
    import requests
    from hab_pointer import agent as a
    from harness.prompts import PromptMode
    print("portal", args.url, requests.get(args.url, timeout=10).status_code)
    print("executor tools", len(a.executor_functions()))
    if observer:
        from hab_pointer import observer_agent as oa
        print("thinker tools", len(oa.thinker_functions()), "prompt chars",
              len(oa.thinker_system_prompt(oa.thinker_functions()) + oa.THINKER_NOTE))
        if check_observer(args):
            print("observer check FAILED")
            return 1
    for task in tasks_of(args):
        t = json.loads((HAB / task).read_text())
        obs = {"goal": t["goal"], "task_portal": t["website"]["id"], "task_challenge_type": t.get("challengeType"),
               "task_category": t.get("category"), "env_base_url": args.url}
        if closure:  # one real closure plan (Bedrock, ~$0.06), without the start screenshot
            from hab_pointer.closure import HABClosurePlanner
            closure = False
            planner = HABClosurePlanner(a._NoKnowledge(), effort="high", graph_mode=args.closure_graph,
                                        result_checks=args.result_checks)
            plan = planner.run(a.task_instruction(obs, PromptMode.GENERAL, args.benchmark_date), None)
            ok = len(plan.milestones) > 1 and "error" not in planner.info
            print(f"closure planner on {Path(task).stem}: {len(plan.milestones)} milestones, "
                  f"{sum(m.description.startswith('Checkpoint:') for m in plan.milestones)} checkpoints, "
                  f"{'ok' if ok else 'FAILED ' + str(planner.info.get('error'))}")
            if not ok:
                return 1
        print(f"{Path(task).stem}: instruction {len(a.task_instruction(obs, PromptMode.GENERAL, args.benchmark_date))} chars, "
              f"{sum(e['type'] == 'llm_judge' for e in t['evals'])}/{len(t['evals'])} judge evals")
    return 0


def tasks_of(args) -> list:
    if args.tasks:
        return args.tasks
    return json.loads(Path(args.tasks_file).read_text())["tasks"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--result-dir", required=True)
    ap.add_argument("--num-envs", type=int, default=8)
    ap.add_argument("--tasks", nargs="*")
    ap.add_argument("--tasks-file", default=str(ROOT / "research/hab_pointer10.json"))
    ap.add_argument("--url", default="http://localhost:3002")
    ap.add_argument("--gate-effort", default="high")
    ap.add_argument("--planner-effort", default=None, help="default max for pointer, high for closurefirst")
    ap.add_argument("--planning", nargs="+", default=["pointer"], choices=list(ARMS),
                    help="one or more arms; with several, their tasks are interleaved under one --num-envs. "
                         "observer = pointer with a text-only executor and a GUI observer model (observer_agent.py)")
    ap.add_argument("--observer-url", default="http://127.0.0.1:8001/v1", help="observer arm: GUI model endpoint")
    ap.add_argument("--observer-model", default="UI-Mate-9B", help="observer arm: served GUI model name")
    ap.add_argument("--context-tokens", type=int, default=None,
                    help="executor context window (compaction at 0.75 of it); default the executor's 131072. Set it "
                         "when the server runs a shorter --max-model-len (co-located observer)")
    ap.add_argument("--plan-view", choices=["full", "current"], default=None,
                    help="what the executor sees of the plan: full (every milestone) or current (the current one + "
                         "case file); default full for pointer, current for closurefirst (11-26)")
    ap.add_argument("--closure-graph", choices=["typed", "base"], default="typed",
                    help="closurefirst stage-2 graph: typed (constraint types + rules, 12-01 default) or base (the "
                         "shared prompt + adjust_graph, every closurefirst run before 12-01)")
    ap.add_argument("--result-checks", choices=["milestone", "inline"], default="inline",
                    help="closurefirst, typed graph: a post-commit check of a result constraint (submitted once, "
                         "confirmation shown) appended to the commit milestone (inline, 12-01 default) or as its own "
                         "checkpoint milestone")
    ap.add_argument("--benchmark-date", action="store_true", help="add HAB's benchmark-date line to the instruction")
    ap.add_argument("--task-timeout-min", type=float, default=180)
    ap.add_argument("--max-steps", type=int, default=None, help="default: HAB's per-task cap")
    ap.add_argument("--max-retries", type=int, default=1)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    arms = []
    for planning in args.planning:
        a = argparse.Namespace(**vars(args))
        a.planning = planning
        a.planner_effort = args.planner_effort or ("high" if planning == "closurefirst" else "max")
        a.plan_view = args.plan_view or ("current" if planning == "closurefirst" else "full")
        arms.append(a)
    if args.check:
        return check(arms[0], closure="closurefirst" in args.planning,
                     observer=any(p in EXECUTOR_VIEW for p in args.planning))
    out = Path(args.result_dir)
    (out / "logs").mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(HAB))
    os.chdir(HAB)
    from harness.config.settings import settings
    tasks = sorted(tasks_of(args), key=lambda p: -settings.get_task_max_steps(Path(p).stem, "screenshot_only"))
    for a in arms:
        config = {k: v for k, v in vars(a).items() if k != "check"}
        config.update({"policy": a.planning, "arms_in_run": args.planning, "benchmark": "HealthAdminBench v3",
                       "prompt_mode": "general", "observation_mode": "screenshot_only",
                       "judge": "bedrock/global.openai.gpt-5.4", "claude_model": "global.anthropic.claude-sonnet-5-5",
                       "tasks": tasks})
        arm_dir(a, out).mkdir(parents=True, exist_ok=True)
        (arm_dir(a, out) / "config.json").write_text(json.dumps(config, indent=2))
    pending = [(a, task) for task in tasks for a in arms]  # longest step cap first, arms interleaved
    running, results = {}, {a.planning: [] for a in arms}
    while pending or running:
        while pending and len(running) < args.num_envs:
            a, task = pending.pop(0)
            tid = Path(task).stem
            if (arm_dir(a, out) / TYPES[tid.split("-", 1)[0]] / tid / "result.txt").exists():
                print(f"skip {a.planning} {tid}: already scored", flush=True)
                continue
            log = open(out / "logs" / (f"{tid}.log" if a.planning == "pointer" else f"{a.planning}-{tid}.log"), "a")
            running[(a.planning, task)] = (a, subprocess.Popen(command(a, task, out), cwd=HAB, env=hab_env(a, out),
                                                               stdout=log, stderr=subprocess.STDOUT), log, time.time())
            print(f"{time.strftime('%H:%M:%S')} start {a.planning} {tid}", flush=True)
        time.sleep(5)
        for key, (a, proc, log, started) in list(running.items()):
            if proc.poll() is None:
                continue
            log.close()
            del running[key]
            record = collect(a, key[1], out)
            record.update({"planning": a.planning, "exit": proc.returncode, "minutes": (time.time() - started) / 60})
            results[a.planning].append(record)
            print(f"{time.strftime('%H:%M:%S')} done {a.planning} {Path(key[1]).stem}: score {record.get('score')} "
                  f"exit {proc.returncode} {record['minutes']:.1f} min", flush=True)
    missing = []
    for planning, recs in results.items():
        (out / ("results.json" if planning == "pointer" else f"results-{planning}.json")).write_text(
            json.dumps(recs, indent=2, default=str))
        missing += [f"{planning}/{r['task']}" for r in recs if r.get("score") is None]
    n = sum(len(r) for r in results.values())
    print(f"{n - len(missing)}/{n} scored" + (f"; unscored: {missing}" if missing else ""))
    return 1 if missing else 0

if __name__ == "__main__":
    sys.exit(main())
