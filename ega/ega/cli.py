"""Command-line entry points: single runs and policy sweeps."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from statistics import mean
from typing import Any

from ega.agents.base import Agent
from ega.envs.base import Environment
from ega.envs.browser.benchmarks import WEBARENA_SITES
from ega.memory import make_policy
from ega.runner import EpisodeResult, EpisodeRunner, RunConfig


MODELS = ("qwen3-32b", "gpt-oss-20b", "qwen3-14b")


def _chat_config(args: argparse.Namespace, model: str) -> Any:
    from ega.agents.chat import ChatConfig

    return ChatConfig(model=model, base_url=args.base_url, max_tokens=args.max_tokens,
                      temperature=args.temperature, reasoning_effort=args.reasoning_effort)


def _needs_reset(args: argparse.Namespace, task: str) -> bool:
    """Whether to restore the shared WebArena sites before an episode of `task`."""
    from ega.envs.browser import benchmarks

    if benchmarks.family_name(task) != "webarena" or args.webarena_reset == "never":
        return False
    return args.webarena_reset == "always" or benchmarks.webarena_changes_state(task)


def _check_resets(args: argparse.Namespace, tasks: list[str], workers: int = 1) -> None:
    resets = [t for t in tasks if _needs_reset(args, t)]
    if not resets:
        return
    if not os.environ.get("WA_FULL_RESET"):
        sys.exit(f"{', '.join(resets[:5])}{' ...' if len(resets) > 5 else ''}: graded on the WebArena sites' "
                 "state, so the sites are reset before each episode. Set WA_FULL_RESET to the reset "
                 "server's URL, or pass --webarena-reset never if you reset them yourself.")
    if workers > 1:
        sys.exit("WebArena resets restart the sites every episode shares: run with --workers 1 "
                 "(or --webarena-reset never).")


def _make_env(args: argparse.Namespace, task: str, seed: int) -> Environment:
    from ega.envs.browser import BrowserGymEnv

    return BrowserGymEnv(task, seed=seed, obs=args.obs, headless=not args.headful,
                         reset_instance=_needs_reset(args, task))


def _make_agent(args: argparse.Namespace, model: str) -> Agent:
    from ega.agents.chat import ChatAgent
    return ChatAgent(_chat_config(args, model))


def _run_one(args: argparse.Namespace, model: str, task: str, policy_name: str, seed: int,
             trace: Path | None, verbose: bool) -> EpisodeResult:
    from ega.envs.browser import benchmarks

    max_steps = args.max_steps or benchmarks.default_max_steps(task)
    policy = make_policy(policy_name, triggers=args.triggers, window=args.window)
    agent = _make_agent(args, model)
    with _make_env(args, task, seed) as env:
        runner = EpisodeRunner(env, agent, policy,
                               RunConfig(max_env_steps=max_steps, max_completion_checks=args.max_completion_checks),
                               trace_path=trace, verbose=verbose)
        result = runner.run(seed)
    result.model = agent.model
    return result


# reporting


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def aggregate(rows: list[dict[str, Any]], by: str = "task") -> list[dict[str, Any]]:
    """One row per model x task x policy, or with by="benchmark" per model x benchmark x policy."""
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        env = r["env"] if by == "task" else r["env"].split(".", 1)[0]
        groups[(r.get("model") or "-", env, r["policy"])].append(r)

    out = []
    for (model, env, policy), rs in sorted(groups.items()):
        n = len(rs)
        k = sum(1 for r in rs if r["success"])
        lo, hi = wilson(k, n)
        out.append({
            "model": model, by: env, "policy": policy, "n": n,
            "success": k / n, "ci95": f"[{lo:.2f},{hi:.2f}]",
            "reward": mean(r["progress"].get("reward", 0.0) for r in rs),
            "false_done": mean(1.0 if r["false_completion"] else 0.0 for r in rs),
            "unverified": mean(1.0 if r["termination"] == "unverified_claim" else 0.0 for r in rs),
            "steps": mean(r["env_steps"] for r in rs),
            "epochs": mean(r["epochs"] for r in rs),
            "tokens_k": mean((r["input_tokens"] + r["output_tokens"]) / 1000 for r in rs),
            "errors": sum(1 for r in rs if r["termination"].startswith("error")),
        })
    return out


def to_markdown(table: list[dict[str, Any]]) -> str:
    if not table:
        return "(no results)"
    cols = list(table[0])
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in table:
        cells = [f"{v:.2f}" if isinstance(v, float) else str(v) for v in row.values()]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def summarize(rows: list[dict[str, Any]]) -> str:
    return ("## By benchmark\n\n" + to_markdown(aggregate(rows, by="benchmark"))
            + "\n\n## By task\n\n" + to_markdown(aggregate(rows)))


# commands


def _tasks(spec: str) -> list[str]:
    return [t.strip() for t in spec.split(",") if t.strip()]


def cmd_run(args: argparse.Namespace) -> None:
    _check_resets(args, [args.env])
    trace = Path(args.trace) if args.trace else None
    r = _run_one(args, args.model, args.env, args.policy, args.seed, trace, verbose=not args.quiet)
    print(json.dumps(r.to_dict(), indent=2, default=str))


def _sweep_job(args: argparse.Namespace, spec: tuple[str, str, str, int]) -> dict[str, Any]:
    model, task, policy, seed = spec
    trace = None
    if args.traces:
        trace = Path(args.out) / "traces" / f"{model.replace('/', '-').replace(':', '-')}_{task}_{policy}_{seed}.jsonl"
    return _run_one(args, model, task, policy, seed, trace, verbose=False).to_dict()


def cmd_sweep(args: argparse.Namespace) -> None:
    tasks = _tasks(args.env)
    _check_resets(args, tasks, args.workers)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    jobs = [(model, task, policy, seed) for model in args.model.split(",") for task in tasks
            for policy in args.policies.split(",") for seed in range(args.seeds)]
    # Sync Playwright is bound to the thread that started it, so episodes run in
    # separate processes.
    rows = []
    with (out / "episodes.jsonl").open("w") as fh, ProcessPoolExecutor(args.workers) as pool:
        for r in pool.map(partial(_sweep_job, args), jobs):
            rows.append(r)
            fh.write(json.dumps(r, default=str) + "\n")
            fh.flush()
            print(f"{r['model']:>18} {r['env']:>24} {r['policy']:>14} seed={r['seed']:<3} "
                  f"success={r['success']!s:<5} reward={r['progress'].get('reward', float('nan')):.2f} "
                  f"steps={r['env_steps']} epochs={r['epochs']} end={r['termination']}", file=sys.stderr)
    md = summarize(rows)
    (out / "summary.md").write_text(md + "\n")
    print(md)


def cmd_tasks(args: argparse.Namespace) -> None:
    from ega.envs.browser import benchmarks

    if args.site and args.benchmark != "webarena":
        sys.exit("--site applies to webarena only")
    ids = benchmarks.task_ids(args.benchmark, site=args.site)
    print(",".join(ids) if args.comma else "\n".join(ids))


def cmd_setup(args: argparse.Namespace) -> None:
    from ega.envs.browser import benchmarks

    if args.benchmark == "miniwob":
        target = benchmarks.setup_miniwob(Path(args.dir) if args.dir else None)
        print(f"MiniWoB++ ready at {target} (commit {benchmarks.MINIWOB_COMMIT[:10]})")
        if args.dir:
            url = (target / "miniwob" / "html" / "miniwob").resolve().as_uri() + "/"
            print(f"Non-default location: export MINIWOB_URL={url}")
        print("Try: ega run --env miniwob.click-test --policy ega")
    elif args.benchmark == "webarena":
        for url in benchmarks.check_webarena():
            print(f"reachable: {url}")
        print("WA_FULL_RESET: " + (os.environ.get("WA_FULL_RESET") or "not set (needed to reset the sites "
                                                                       "between episodes of state-changing tasks)"))
        print("OPENAI_API_KEY: " + ("set" if os.environ.get("OPENAI_API_KEY") else
                                    "not set (needed for tasks graded by the LLM judge)"))
        print("Try: ega run --env webarena.310 --policy ega")
    else:
        print(f"ServiceNow instance ready: {benchmarks.check_workarena()}")
        print("Try: ega run --env workarena.servicenow.order-ipad-pro --policy ega")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ega", description="Environment-Grounded Amnesia agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--triggers", default="interval:8,error:2,stall:4",
                        help="amnesia triggers, e.g. interval:8,error:2,stall:4,context:60000,checkpoint")
        sp.add_argument("--window", type=int, default=6, help="k for the sliding-window baseline")
        sp.add_argument("--max-steps", type=int, default=None,
                        help="environment action budget (default: WebArena 30, WorkArena 15 for L1 and "
                             "50 for L2/L3, MiniWoB++ 30)")
        sp.add_argument("--max-completion-checks", type=int, default=3,
                        help="fresh-context re-checks of a completion claim before giving up")
        sp.add_argument("--base-url", default=None,
                        help="OpenAI-compatible endpoint for the agent (default: $EGA_BASE_URL, else the "
                             "local Ollama server at http://localhost:11434/v1)")
        sp.add_argument("--max-tokens", type=int, default=8192, help="output tokens per response")
        sp.add_argument("--temperature", type=float, default=None,
                        help="sampling temperature (default: the server's, i.e. the model's own)")
        sp.add_argument("--reasoning-effort", choices=["none", "low", "medium", "high"], default=None,
                        help="none turns Qwen3 thinking off; low/medium/high set gpt-oss's effort "
                             "(default: the model's own)")
        sp.add_argument("--env", required=True,
                        help="benchmark task id: webarena.<n>, workarena.servicenow.<task>, or "
                             "miniwob.<task> (`ega tasks <benchmark>` lists them); sweep accepts a "
                             "comma-separated list")
        sp.add_argument("--webarena-reset", choices=["auto", "always", "never"], default="auto",
                        help="restore the WebArena sites (WA_FULL_RESET) before each episode: auto = for "
                             "tasks graded on the sites' state")
        sp.add_argument("--obs", choices=["axtree", "screenshot", "both"], default="axtree",
                        help="what the agent is shown (the supported models are text-only, so "
                             "screenshots are dropped)")
        sp.add_argument("--headful", action="store_true", help="show the browser window")

    run = sub.add_parser("run", help="run one episode")
    common(run)
    run.add_argument("--model", default=MODELS[0],
                     help=f"model id, or an alias: {', '.join(MODELS)}")
    run.add_argument("--policy", default="ega",
                     choices=["full", "window", "summary", "ega", "ega+hint", "ega-noverify", "aef", "aef-noverify"])
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--trace", default=None, help="write a JSONL trace here")
    run.add_argument("--quiet", action="store_true")
    run.set_defaults(func=cmd_run)

    sw = sub.add_parser("sweep", help="compare memory policies across models, tasks and seeds")
    common(sw)
    sw.add_argument("--model", default=",".join(MODELS),
                    help="comma-separated model ids or aliases, all served at --base-url")
    sw.add_argument("--policies", default="full,window,summary,ega-noverify,ega")
    sw.add_argument("--seeds", type=int, default=20)
    sw.add_argument("--out", default="results")
    sw.add_argument("--traces", action="store_true", help="also write per-episode traces")
    sw.add_argument("--workers", type=int, default=1, help="episodes to run in parallel")
    sw.set_defaults(func=cmd_sweep)

    ts = sub.add_parser("tasks", help="list a benchmark's task ids")
    ts.add_argument("benchmark", choices=["webarena", "workarena", "miniwob"])
    ts.add_argument("--site", choices=WEBARENA_SITES, default=None, help="webarena: only tasks that use this site")
    ts.add_argument("--comma", action="store_true", help="one comma-separated line (for --env)")
    ts.set_defaults(func=cmd_tasks)

    st = sub.add_parser("setup", help="miniwob: download it; webarena/workarena: check the instance")
    st.add_argument("benchmark", choices=["webarena", "workarena", "miniwob"])
    st.add_argument("--dir", default=None, help="miniwob checkout location (default: ~/.cache/ega/miniwob-plusplus)")
    st.set_defaults(func=cmd_setup)

    return p


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load KEY=VALUE lines from .env into the environment without overriding existing vars."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
