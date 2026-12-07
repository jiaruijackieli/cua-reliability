"""Pointer harness (research/pointer_harness, the same agent as osworld_pointer.py) on OSWorld 2.x.

Uses the OSWorld-V2 checkout (~/OSWorld-V2, release osworld-v2.1): its DesktopEnv, AWS provider and AMI, Python task
classes (evaluation_examples/task_class) and lib_run_single.run_single_example, so setup, the step loop, inline
checkpoint evaluation and scoring are V2's own. Only the agent is ours. Separate from osworld_pointer.py, which
imports the OSWorld 1.0 checkout.

Differences from the 1.0 runner that the V2 harness forces:
  * V2 calls agent.reset(logger) without the VM's IP, before env.reset(), so V2PointerAgent takes the IP from the
    DesktopEnv it is bound to (each task gets a fresh DesktopEnv, so the IP does not change).
  * V2 has no save_closure_report hook; pointer.json is written here after the episode.
  * --task-timeout-min ends the episode early but the final state is still evaluated (status "evaluated",
    stopped_by "wall_time"); the 1.0 runner recorded an infrastructure error instead.

    PY=~/OSWorld-V2/.venv/bin/python
    $PY ~/research/scripts/osworld_v2_pointer.py --check --model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 --result-dir OUT
    $PY ~/research/scripts/osworld_v2_pointer.py --model Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 \
        --result-dir ~/OSWorld-V2/results/RUN --num-envs 8 --max-steps 500 --checkpoint-steps 50,150,300

Results: RESULT_DIR/pointer/<model>/tasks/<id>/ (result.txt, result_step_N.txt, checkpoint_evals.jsonl, traj.jsonl,
pointer.json, status.json).
"""
import argparse
import concurrent.futures
import hashlib
import json
import logging
import multiprocessing
import os
from pathlib import Path
import signal
import sys
import time
import traceback

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
V2 = Path(os.environ.get("OSWORLD_V2_DIR", ROOT / "OSWorld-V2"))
sys.path[:0] = [str(V2), str(ROOT / "research"), str(ROOT / "research/vendor")]

CLAUDE_MODEL = "global.anthropic.claude-sonnet-5-5"  # gate + planner, as in osworld_pointer.py
TASKS_FILE = ROOT / "research/v2_pointer10.json"
DOMAIN = "tasks"  # V2's test_v2.json has one domain
AMI_REGION_SIZE = ("us-east-1", (1920, 1080))
CLIENT_PASSWORD = "osworld-public-evaluation"  # V2 image credentials (README FAQ)


class WallTime(BaseException):
    """BaseException so the agent's and executor's retry loops (except Exception) cannot swallow it."""


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    tmp.replace(path)


def task_path(task_id):
    return V2 / "evaluation_examples/task_class" / f"task_{task_id}.py"


def make_agent(args):
    from pointer_harness.agent import PointerAgent

    class V2PointerAgent(PointerAgent):
        desktop_env = None  # set by one_task; V2's lib_run_single never passes vm_ip

        def reset(self, _logger=None, vm_ip=None, **kwargs):
            super().reset(_logger, vm_ip=vm_ip or getattr(self.desktop_env, "vm_ip", None), **kwargs)

        def predict(self, instruction, obs):
            ip = getattr(self.desktop_env, "vm_ip", None)
            if ip and (self.env is None or self.env.vm_ip != ip):
                from pointer_harness.vm import VMHandle
                self.env = self.executor.env = VMHandle(ip, self.desktop_env.server_port,
                                                        self.desktop_env.chromium_port)
            return super().predict(instruction, obs)

    return V2PointerAgent(args.model, args.base_url, claude_model=args.claude_model, gate_effort=args.gate_effort,
                          planner_effort=args.planner_effort, use_gate=not args.no_gate, max_tokens=args.max_tokens,
                          inner_budget=args.inner_budget, context_tokens=args.context_tokens, planning=args.planning,
                          closure_options={"graph_samples": args.graph_samples, "graph_review": args.graph_review,
                                           "rule": args.closure_rule, "graph_derived": not args.no_graph_derived})


def lib_args(args):
    """The attributes V2's run_single_example reads (defaults of scripts/python/run_multienv_claude.py)."""
    return argparse.Namespace(sleep_after_execution=args.sleep_after_execution,
                              checkpoint_eval_mode="inline" if args.checkpoint_steps else "off",
                              checkpoint_steps=args.checkpoint_steps, trace_guest=False, result_dir=args.result_dir,
                              model=args.model, action_space="pyautogui", observation_type="screenshot",
                              max_steps=args.max_steps)


def read_checkpoints(out):
    path = out / "checkpoint_evals.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [{k: r.get(k) for k in ("step", "status", "score")} for r in rows]


def one_task(args_dict, task_id):
    args = argparse.Namespace(**args_dict)
    out = Path(args.result_dir) / args.model / DOMAIN / task_id
    out.mkdir(parents=True, exist_ok=True)
    if (out / "status.json").exists():
        previous = json.loads((out / "status.json").read_text())
        if previous["status"] == "evaluated":
            return previous
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(out / "worker.log"), logging.StreamHandler()])
    env = agent = None
    started = time.time()
    result = {"model": args.model, "domain": DOMAIN, "task_id": task_id, "status": "running", "score": None,
              "started_at": started, "release": os.environ.get("OSWORLD_BENCHMARK_RELEASE")}
    write_json(out / "status.json", result)

    def timeout_handler(*_):
        raise WallTime(f"Task exceeded {args.task_timeout_min} minute wall-time limit")

    signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(60 * args.task_timeout_min)
    try:
        import boto3
        from desktop_env.desktop_env import DesktopEnv
        from desktop_env.providers.aws import manager as aws_manager
        import lib_run_single
        from task_loader import load_task_from_file
        allocate = aws_manager._allocate_vm

        def tagged_allocate(*pos, **kwargs):
            # Desktops still shutting down count against the vCPU quota: wait for room instead of failing
            for attempt in range(60):
                try:
                    instance_id = allocate(*pos, **kwargs)
                    break
                except Exception as exc:
                    if "VcpuLimitExceeded" not in str(exc) or attempt == 59:
                        raise
                    logging.warning("vCPU quota full; retrying desktop allocation in 30 s")
                    time.sleep(30)
            try:
                boto3.client("ec2", region_name=os.environ["AWS_REGION"]).create_tags(
                    Resources=[instance_id], Tags=[{"Key": "Experiment", "Value": os.environ["BASELINE_EXPERIMENT"]}])
            except Exception:
                logging.exception("Could not tag desktop; its TTL still applies")
            return instance_id

        aws_manager._allocate_vm = tagged_allocate
        example = load_task_from_file(str(task_path(task_id)))
        ami = example.get("image") or aws_manager.get_default_ami_id(
            region=os.environ["AWS_REGION"], screen_size=AMI_REGION_SIZE[1], os_type="Ubuntu")
        result.update(ami=ami, instance_type=example.get("instance_type") or aws_manager.INSTANCE_TYPE,
                      volume_size=example.get("volume_size"))
        agent = make_agent(args)
        env = DesktopEnv(provider_name="aws", region=os.environ["AWS_REGION"], snapshot_name=ami,
                         action_space="pyautogui", screen_size=AMI_REGION_SIZE[1], headless=True, os_type="Ubuntu",
                         require_a11y_tree=False, enable_proxy=False, client_password=CLIENT_PASSWORD,
                         instance_type=example.get("instance_type"), volume_size=example.get("volume_size"),
                         cache_dir=str(Path(args.cache_dir) / task_id), force_disable_vnc=True,
                         force_disable_recording=True)
        agent.desktop_env = env
        scores = []
        try:
            lib_run_single.run_single_example(agent, env, example, args.max_steps, example["instruction"],
                                              lib_args(args), str(out), scores)
        except WallTime:
            # The step loop was cut short; score the state the agent left, like a step cap would
            signal.alarm(0)
            logging.warning("Wall-time limit reached at step %s; evaluating the final state", agent.state.step_count)
            result["stopped_by"] = "wall_time"
            lib_run_single._persist_evaluation_result(env.evaluate(), str(out), scores)
        result.update(status="evaluated", score=scores[-1])
    except (Exception, WallTime):  # WallTime here = the limit hit before the step loop (VM start, setup)
        result.update(status="infrastructure_error", error=traceback.format_exc())
        logging.exception("Task could not be evaluated")
    finally:
        signal.alarm(0)
        if agent is not None:
            result.update(steps=agent.state.step_count, inference=agent.inference_stats)
            try:
                agent.save_closure_report(str(out))  # pointer.json: gate, plan, Claude usage, tool counts
            except Exception:
                logging.exception("Could not write pointer.json")
        result["checkpoints"] = read_checkpoints(out)
        if env is not None:
            try:
                env.close()
            except Exception:
                logging.exception("Environment cleanup failed")
        result["seconds"] = time.time() - started
        write_json(out / "status.json", result)
    return result


def check(args):
    """No VM, no GPU: V2 imports, every selected task class loads, and the agent builds against V2's runner."""
    import lib_run_single  # noqa: F401
    from desktop_env.desktop_env import DesktopEnv  # noqa: F401
    from desktop_env.providers.aws.manager import get_default_ami_id
    from task_loader import load_task_from_file
    ami = get_default_ami_id(region=AMI_REGION_SIZE[0], screen_size=AMI_REGION_SIZE[1], os_type="Ubuntu")
    assert ami == "ami-01017272139e01feb", ami
    for t in args.tasks:
        example = load_task_from_file(str(task_path(t)))
        assert example["instruction"] and not example.get("proxy") and not example.get("user_simulator"), t
    assert os.environ.get("OSWORLD_FILE_BASE_URL") and Path(os.environ["OSWORLD_FILE_BASE_URL"]).is_dir()
    agent = make_agent(args)
    assert agent.planning == args.planning, agent.planning

    class FakeEnv:
        vm_ip, server_port, chromium_port = "10.0.0.1", 5000, 9222
    agent.desktop_env = FakeEnv()
    agent.reset(logging.getLogger("check"))
    assert agent.env is not None and agent.env.vm_ip == "10.0.0.1" and agent.executor.env is agent.env
    # A real Claude call in this venv, the way the gate and planner make it (streamed, output_config effort): V2's
    # lockfile pins anthropic 0.64, which rejects output_config (run aborted 2026-11-09 22:36 UTC)
    from pointer_harness.claude_agents import make_bedrock_client
    with make_bedrock_client().messages.stream(model=args.claude_model, max_tokens=2048, output_config={"effort": "low"},
                                               messages=[{"role": "user", "content": "Reply with OK"}]) as stream:
        reply = "".join(b.text for b in stream.get_final_message().content if b.type == "text")
    assert reply.strip(), reply
    import anthropic
    print(f"V2 check passed: {len(args.tasks)} tasks load, AMI {ami}, agent binds the VM IP, "
          f"Claude {args.claude_model} answers (anthropic {anthropic.__version__})", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True, help="executor model served at --base-url")
    p.add_argument("--base-url", required=True)
    p.add_argument("--result-dir", required=True)
    p.add_argument("--claude-model", default=CLAUDE_MODEL)
    p.add_argument("--gate-effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--planner-effort", default=None, choices=["low", "medium", "high", "xhigh", "max"],
                   help="default max for pointer, high for closurefirst (as in osworld_pointer.py)")
    p.add_argument("--planning", default="pointer", choices=["pointer", "closurefirst"],
                   help="planning module: Pointer's planner or constraint closure planning; everything else the same")
    p.add_argument("--graph-samples", type=int, default=1, help="closurefirst: sample the graph N times, union of D")
    p.add_argument("--graph-review", action="store_true", help="closurefirst: extra pass that adds missing D edges")
    p.add_argument("--closure-rule", default="exact", help="closurefirst: ordering rule")
    p.add_argument("--no-graph-derived", action="store_true", help="closurefirst ablation: no derived constraints")
    p.add_argument("--no-gate", action="store_true")
    p.add_argument("--inner-budget", type=int, default=20, help="executor LLM turns per environment step")
    p.add_argument("--context-tokens", type=int, default=131072)
    p.add_argument("--num-envs", type=int, default=8)
    p.add_argument("--max-steps", type=int, default=500, help="V2's official runs use 500")
    p.add_argument("--checkpoint-steps", default="50,150,300", help="inline evals (V2 official: 150,300); '' = off")
    p.add_argument("--sleep-after-execution", type=float, default=1.0)
    p.add_argument("--max-tokens", type=int, default=16384)
    p.add_argument("--task-timeout-min", type=int, default=360)
    p.add_argument("--tasks", nargs="+", help=f"task ids (default: {TASKS_FILE.name})")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    args.tasks = args.tasks or json.loads(TASKS_FILE.read_text())["tasks"]
    args.cache_dir = str(V2 / "cache/tasks")
    if args.planner_effort is None:
        args.planner_effort = "high" if args.planning == "closurefirst" else "max"
    if args.check:
        check(args)
        return
    args.result_dir = os.path.join(args.result_dir, args.planning)
    os.environ.setdefault("BASELINE_EXPERIMENT", f"{args.planning}-v2")  # desktop tag for cleanup
    files = ["research/scripts/osworld_v2_pointer.py", "research/v2_pointer10.json"] + [
        f"research/pointer_harness/{f}" for f in ("agent.py", "executor.py", "claude_agents.py", "closure_planner.py",
                                                  "gui.py", "vm.py")] + [
        f"research/vendor/pointer/{f}" for f in ("prompts.py", "tools.py", "types.py", "utils.py", "knowledge.py")]
    if args.planning == "closurefirst":
        files += [f"research/constraint_closure/{f}" for f in ("planner.py", "closure.py", "optimizer.py", "graph.py",
                                                                "prompts.py")]
    write_json(Path(args.result_dir) / args.model / "config.json", {
        **vars(args), "policy": args.planning, "benchmark": "OSWorld 2.x", "release": os.environ.get("OSWORLD_BENCHMARK_RELEASE"),
        "agent": "Pointer harness port: Claude feasibility gate + planner, open-model all-tools executor" + (
            "; planner = constraint closure planning (graph + ClosureFirst schedule as milestones)"
            if args.planning == "closurefirst" else ""),
        "upstream": "github.com/Pointer-so/OSWorld@1c4c9f23374dfcfa5f00a2f0941ba793571799ec", "thinking": True,
        "enable_proxy": False, "verifier": False, "client_password": "V2 default",
        "eval_model": {k: os.environ.get(k) for k in ("OSWORLD_EVAL_MODEL_PROVIDER", "OSWORLD_EVAL_MODEL_NAME")},
        "experiment_tag": os.environ["BASELINE_EXPERIMENT"],
        "task_sha256": {t: hashlib.sha256(task_path(t).read_bytes()).hexdigest() for t in args.tasks},
        "sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in files}})
    results = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.num_envs,
            mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        futures = [pool.submit(one_task, vars(args), t) for t in args.tasks]
        for f in concurrent.futures.as_completed(futures):
            r = f.result()
            results.append(r)
            write_json(Path(args.result_dir) / args.model / "progress.json", results)
            print(f"{args.planning}-v2/{args.model}: {len(results)}/{len(args.tasks)} {r['task_id']} {r['status']} "
                  f"score={r['score']} checkpoints={r.get('checkpoints')}", flush=True)
    errors = sum(r["status"] != "evaluated" for r in results)
    print(f"Completed {args.planning}-v2/{args.model}: {len(results) - errors}/{len(args.tasks)} evaluated, "
          f"{errors} infrastructure errors", flush=True)
    if errors:
        sys.exit(2)


if __name__ == "__main__":
    main()
