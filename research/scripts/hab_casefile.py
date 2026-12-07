"""Run the casefile arm (research/hab_casefile: with --executor-model only the planner is Claude Opus
5.5 and harvest, operator and audits run on the open model; without it every role is Opus) on HealthAdminBench tasks, N at a time.

    python research/scripts/hab_casefile.py --result-dir RUN --num-envs 4 [--tasks-file research/hab_pointer10.json]
        [--executor-model Qwen3.8-27B --executor-base-url http://127.0.0.1:8000/v1]
        [--tasks benchmark/v3/tasks/prior_auth/emr-easy-4.json ...] [--check]

Each task runs research/hab_pointer/run_task.py (HAB's run_benchmark.py with the Bedrock gpt-5.4 judge) with the
casefile agent, prompt mode general, observation `both` (accessibility tree + screenshot), DOM action space, HAB's
per-task step cap for that observation mode, one HAB retry for a crashed attempt. Without --executor-model there is
no GPU (everything is Bedrock); with it the open-model roles call the vLLM endpoint (run_casefile_hab.sh on a GPU host).
Per-task records go to RUN/casefile/<type>/<task>/ (casefile.json, evidence.json, turns.jsonl, step PNGs); after
HAB scores a task its score (points / max, 0-1) is written there as result.txt and HAB's record as hab_result.json.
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
OBS = "both"


def hab_env(args, out: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(HAB), str(ROOT / "research"), str(ROOT / "research/vendor")])
    env["HAB_ROOT"] = str(HAB)
    env["CASEFILE_HAB_OUT"] = str(out / "casefile")
    env["HAB_JUDGE_USAGE_FILE"] = str(out / "judge-usage.jsonl")
    env.setdefault("AWS_REGION", "us-east-1")
    env["CASEFILE_V3_RULES"] = str(args.v3_rules)
    return env


def command(args, task: str, out: Path) -> list:
    cmd = [str(HAB / ".venv/bin/python"), str(ROOT / "research/hab_pointer/run_task.py"),
           "--agent-module", "hab_casefile.agent", "--agent", "casefile", "--model", "claude-opus-5-5",
           "--run-label", run_label(args),
           "--agent-setting", f"drafts={args.drafts}",
           "--agent-setting", f"wall_minutes={args.task_timeout_min}",
           "--agent-setting", f"planner_layout={args.planner_layout}",
           "--agent-setting", f"evidence_diff={int(args.evidence_diff)}",
           "--agent-setting", f"decide_effort={args.decide_effort}",
           "-p", "general", "-o", OBS, "-a", "dom", "--max-retries", str(args.max_retries),
           "--url", args.url, "--tasks", task, "--output", str(out / "hab")]
    if args.executor_model:
        cmd += ["--agent-setting", f"executor_model={args.executor_model}",
                "--agent-setting", f"executor_base_url={args.executor_base_url}"]
    if args.draft_model:
        cmd += ["--agent-setting", f"draft_model={args.draft_model}"]
    if args.planner == "open":
        cmd += ["--agent-setting", "planner=open"]
    if args.max_steps:
        cmd += ["--max-steps", str(args.max_steps)]
    return cmd


def run_label(args) -> str:
    if args.planner == "open":
        return f"casefile-{args.executor_model.lower()}"  # every role on the open model
    return "casefile-opus-5-5" + (f"+{args.executor_model.lower()}" if args.executor_model else "")


def collect(task: str, out: Path) -> dict:
    tid = Path(task).stem
    kind = TYPES[tid.split("-", 1)[0]]
    stats = list((out / "hab").glob(f"*/{OBS}/general/v3/{kind}/{tid}/statistics.json"))
    dest = out / "casefile" / kind / tid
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


def tasks_of(args) -> list:
    if args.tasks:
        return args.tasks
    return json.loads(Path(args.tasks_file).read_text())["tasks"]


def descendants(pid: int) -> list:
    """(pid, command) of every descendant of pid, from one `ps` listing (no psutil: not in HAB's venv everywhere)."""
    rows = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    kids, cmd = {}, {}
    for line in rows.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
            cmd[int(parts[0])] = parts[2] if len(parts) > 2 else ""
    out, todo = [], list(kids.get(pid, []))
    while todo:
        p = todo.pop()
        out.append((p, cmd.get(p, "")))
        todo += kids.get(p, [])
    return out


def kill_tree(proc) -> None:
    pids = [p for p, _ in descendants(proc.pid)]
    for p in [proc.pid, *pids]:
        try:
            os.kill(p, 9)
        except (ProcessLookupError, PermissionError):
            pass
    proc.wait()


def hung(args, proc, t0: float, watch: dict, now: float) -> str:
    """Why a still-running task process should be killed, or "". 11-19: fax-medium-5's Playwright driver died
    (EPIPE) right after the start URL and the task process then waited forever, holding the run until the host's
    hard stop. A live task always has a Playwright driver (`... run-driver`) below it; a task whose driver has been
    gone for --driver-grace-min is hung. Backstop: a process older than every attempt's wall limit + 30 min."""
    if any("run-driver" in c for _, c in descendants(proc.pid)):
        watch["driver_seen"] = now
    elif now - t0 > 300 and now - watch.get("driver_seen", t0) > args.driver_grace_min * 60:
        return f"no Playwright driver for {(now - watch.get('driver_seen', t0)) / 60:.0f} min"
    cap = (args.max_retries + 1) * args.task_timeout_min + 30
    if now - t0 > cap * 60:
        return f"process older than {cap:.0f} min"
    return ""


def write_unscored(task: str, out: Path, reason: str, minutes: float) -> dict:
    """A task the harness could not run to a score (hung twice) is recorded as score 0, so the report counts it
    in the denominator instead of silently dropping it (11-19 dev20 reported 19 tasks for that reason)."""
    tid = Path(task).stem
    kind = TYPES[tid.split("-", 1)[0]]
    dest = out / "casefile" / kind / tid
    dest.mkdir(parents=True, exist_ok=True)
    stub = {"task_id": tid, "model": None, "executor_model": None, "steps": 0, "step_limit": None,
            "seconds": minutes * 60, "stopped_by": "harness_hang", "outcome": "harness_hang", "error": reason,
            "flagged": False, "unresolved_at_end": False, "precommit_audits": 0, "precommit_rejections": 0,
            "final_audit_rounds": 0, "overrides": [], "blocked": [], "evidence_screens": 0, "work_order": None,
            "review_issues": [], "usage": {"calls": 0, "usd": 0.0}, "executor_usage": None}
    if not (dest / "casefile.json").exists():
        (dest / "casefile.json").write_text(json.dumps(stub, indent=1))
    record = {"task": tid, "kind": kind, "score": 0.0, "error": f"harness_hang: {reason}", "run": None}
    (dest / "hab_result.json").write_text(json.dumps(record, indent=2))
    (dest / "result.txt").write_text("0.0\n")
    return record


def check(args) -> int:
    sys.path[:0] = [str(HAB), str(ROOT / "research"), str(ROOT / "research/vendor")]
    os.chdir(HAB)
    import requests
    from hab_casefile import agent as a  # noqa: F401
    print("portal", args.url, requests.get(args.url, timeout=10).status_code)
    if args.executor_model:
        served = [m["id"] for m in requests.get(f"{args.executor_base_url}/models", timeout=10).json()["data"]]
        print("executor endpoint", args.executor_base_url, served)
        if args.executor_model not in served:
            print(f"executor model {args.executor_model!r} is not served there")
            return 1
    from harness.config.settings import settings
    for task in tasks_of(args):
        print(Path(task).stem, "step cap", settings.get_task_max_steps(Path(task).stem, OBS))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--result-dir", required=True)
    ap.add_argument("--num-envs", type=int, default=4)
    ap.add_argument("--tasks", nargs="*")
    ap.add_argument("--tasks-file", default=str(ROOT / "research/hab_pointer10.json"))
    ap.add_argument("--url", default="http://localhost:3002")
    ap.add_argument("--drafts", type=int, default=3)
    ap.add_argument("--planner-layout", choices=["shared", "legacy"], default="shared",
                    help="shared: one cached prefix for every planner call (11-17); legacy: per-role prompts")
    ap.add_argument("--evidence-diff", type=int, choices=[0, 1], default=1,
                    help="1: revisited screens shown to the planner as their changes (lossless)")
    ap.add_argument("--decide-effort", default="xhigh", help="effort of every planner call")
    ap.add_argument("--draft-model", default=None, help="model for the K drafts (e.g. sonnet); default the planner's")
    ap.add_argument("--planner", choices=["claude", "open"], default="claude",
                    help="open: drafts, reconcile and review on --executor-model too (all-open arm, no Claude)")
    ap.add_argument("--executor-model", default=None, help="open model for harvest, operator and audits (vLLM served name)")
    ap.add_argument("--executor-base-url", default="http://127.0.0.1:8000/v1")
    ap.add_argument("--task-timeout-min", type=float, default=180)
    ap.add_argument("--max-steps", type=int, default=None, help="default: HAB's per-task cap")
    ap.add_argument("--max-retries", type=int, default=1)
    ap.add_argument("--driver-grace-min", type=float, default=10,
                    help="kill a task whose Playwright driver has been gone this long (hung; relaunched once)")
    ap.add_argument("--hang-restarts", type=int, default=1, help="relaunches of a hung task before it scores 0")
    ap.add_argument("--v3-rules", type=int, choices=[0, 1], default=1,
                    help="0: drop the two v3 playbook rules (surgical case type, authorization note category)")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if args.planner == "open" and not args.executor_model:
        ap.error("--planner open needs --executor-model")
    args.tasks_file = str(Path(args.tasks_file).resolve())  # before chdir(HAB)
    if args.check:
        return check(args)
    out = Path(args.result_dir).resolve()
    (out / "logs").mkdir(parents=True, exist_ok=True)
    (out / "casefile").mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(HAB))
    os.chdir(HAB)
    from harness.config.settings import settings
    tasks = sorted(tasks_of(args), key=lambda p: -settings.get_task_max_steps(Path(p).stem, OBS))
    config = {k: v for k, v in vars(args).items() if k != "check"}
    config.update({"arm": "casefile", "benchmark": "HealthAdminBench v3", "prompt_mode": "general",
                   "observation_mode": OBS, "action_space": "dom", "judge": "bedrock/global.openai.gpt-5.4",
                   "claude_model": "global.anthropic.claude-opus-5-5",
                   "open_model": args.executor_model,
                   "planner_model": args.executor_model if args.planner == "open" else "global.anthropic.claude-opus-5-5",
                   "tasks": tasks})
    (out / "casefile" / "config.json").write_text(json.dumps(config, indent=2))
    if not (out / "started-at.txt").exists():
        (out / "started-at.txt").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")
    pending, running, results, hangs, first_start = list(tasks), {}, [], {}, {}
    while pending or running:
        while pending and len(running) < args.num_envs:
            task = pending.pop(0)
            tid = Path(task).stem
            if (out / "casefile" / TYPES[tid.split("-", 1)[0]] / tid / "result.txt").exists():
                print(f"skip {tid}: already scored", flush=True)
                continue
            log = open(out / "logs" / f"{tid}.log", "a" if tid in hangs else "w")
            print(f"start {tid}" + (f" (relaunch {hangs[tid]} after a hang)" if tid in hangs else ""), flush=True)
            first_start.setdefault(tid, time.time())
            running[tid] = (subprocess.Popen(command(args, task, out), cwd=HAB, env=hab_env(args, out), stdout=log,
                                             stderr=subprocess.STDOUT), task, log, time.time(), {})
        for tid, (proc, task, log, t0, watch) in list(running.items()):
            if proc.poll() is None:
                why = hung(args, proc, t0, watch, time.time())
                if not why:
                    continue
                kill_tree(proc)
                log.write(f"\n[watchdog] killed after {(time.time() - t0) / 60:.1f} min: {why}\n")
                log.close()
                del running[tid]
                hangs[tid] = hangs.get(tid, 0) + 1
                print(f"hung {tid}: {why}", flush=True)
                if hangs[tid] <= args.hang_restarts:
                    pending.insert(0, task)
                else:
                    rec = write_unscored(task, out, why, (time.time() - first_start[tid]) / 60)
                    rec.update({"exit": None, "minutes": (time.time() - first_start[tid]) / 60})
                    results.append(rec)
                    print(f"done {tid}: score 0.0 (harness hang, not relaunched again)", flush=True)
                continue
            log.close()
            rec = collect(task, out)
            rec.update({"exit": proc.returncode, "minutes": (time.time() - first_start[tid]) / 60,
                        "hang_relaunches": hangs.get(tid, 0)})
            results.append(rec)
            print(f"done {tid}: score {rec.get('score')} exit {proc.returncode} {rec['minutes']:.1f} min", flush=True)
            del running[tid]
        time.sleep(5)
    (out / "results.json").write_text(json.dumps(results, indent=2, default=str))
    (out / "finished-at.txt").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
