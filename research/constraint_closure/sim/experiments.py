"""Constraint Closure experiments: optimality, none vs closurefirst, and ablations.

    cd research && PYTHONPATH=.:../OSWorld uv run --project ../OSWorld python -m constraint_closure.sim.experiments --out sim_results

Writes results.json and report.md to --out. All episodes for one trial share a random seed across
policies (common random numbers), so differences between policies are paired.

    --experiments e4        run only E4 and merge it into an existing results.json

Policy names accept "+"-separated variants: noreopen, checksN (N checks at the closure point), progN
(progress check every N writers of an open constraint).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import time
from statistics import mean

from ..closure import build_schedule
from ..graph import build_precedence, closure_objective, perturb
from ..optimizer import RULES, closure_first, optimal_order, planner_order
from ..bench.scenarios import SCENARIOS
from .simulator import SimConfig, simulate
from .synthetic import random_task

BASE_POLICIES = ["none", "closurefirst"]


# aggregation

def ci95(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return 1.96 * math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1) / len(xs))


def aggregate(eps) -> dict:
    delays = [d for e in eps for d in e.detection_delays]
    passed = sum(e.passed_verifications for e in eps)
    succ = [float(e.success) for e in eps]
    return {
        "n": len(eps),
        "success": mean(succ), "success_ci": ci95(succ),
        "csr": mean(e.constraint_satisfaction for e in eps),
        "verifications": mean(e.verifications for e in eps),
        "stale_rate": sum(e.stale_verifications for e in eps) / passed if passed else 0.0,
        "detection_delay": mean(delays) if delays else 0.0,
        "detected_frac": (sum(e.detected for e in eps) / max(1, sum(e.violations for e in eps))),
        "recovery": mean(e.recovery_actions for e in eps),
        "actions": mean(e.actions for e in eps),
        "final_violations": mean(e.final_violations for e in eps),
        "objective": mean(e.objective for e in eps),
        "planner_objective": mean(e.planner_objective for e in eps),
    }


def variant_cfg(cfg: SimConfig, variant: str) -> SimConfig:
    kw = {**cfg.__dict__, "reopen": True}
    for tok in filter(None, variant.split("+")):
        if tok == "noreopen":
            kw["reopen"] = False
        elif tok.startswith("checks"):
            kw["closure_checks"] = int(tok[6:])
        elif tok.startswith("prog"):
            kw["progress_every"] = int(tok[4:])
        else:
            raise ValueError(f"unknown policy variant {tok!r}")
    return SimConfig(**kw)


def run_policies(tasks, policies, cfg: SimConfig, seed: int, noise=(0.0, 0.0), rule="ratio_ls", reps: int = 1,
                 return_eps: bool = False):
    """tasks: list of gold TaskGraphs. The believed graph is the gold one, optionally perturbed."""
    out = {p: [] for p in policies}
    cfgs = {p: variant_cfg(cfg, p.partition("+")[2]) for p in policies}
    for i, gold in enumerate(tasks):
        believed = perturb(gold, noise[0], noise[1], random.Random(seed * 7919 + i)) if any(noise) else gold
        scheds = {p: build_schedule(believed, p.split("+")[0], rule) for p in policies}
        for r in range(reps):
            for p in policies:
                rng = random.Random(seed * 1_000_003 + i * 101 + r)
                out[p].append(simulate(gold, believed, p.split("+")[0], cfgs[p], rng, rule, schedule=scheds[p]))
    agg = {p: aggregate(eps) for p, eps in out.items()}
    return (agg, out) if return_eps else agg


# experiments

def exp_optimality(trials: int, seed: int, sizes=(6, 8, 10, 12, 14, 16, 18), m: int = 4) -> dict:
    res = {}
    for n in sizes:
        ratios = {r: [] for r in ("planner",) + RULES}
        times = {r: [] for r in RULES + ("optimal",)}
        for t in range(trials):
            g = random_task(n, m, random.Random(seed * 31 + n * 1000 + t))
            preds = build_precedence(g).preds
            t0 = time.perf_counter()
            opt = closure_objective(optimal_order(g, preds), g)
            times["optimal"].append(time.perf_counter() - t0)
            ratios["planner"].append(closure_objective(planner_order(g, preds), g) / opt)
            for r in RULES:
                t0 = time.perf_counter()
                val = closure_objective(closure_first(g, preds, r), g)
                times[r].append(time.perf_counter() - t0)
                ratios[r].append(val / opt)
        res[n] = {r: {"mean_ratio": mean(v), "max_ratio": max(v), "optimal_frac": mean(x < 1 + 1e-9 for x in v)}
                  for r, v in ratios.items()}
        res[n]["ms"] = {r: 1000 * mean(v) for r, v in times.items()}
    scen = {}
    for name, g in SCENARIOS.items():
        preds = build_precedence(g).preds
        opt = closure_objective(optimal_order(g, preds), g)
        scen[name] = {"optimal": opt, "planner": closure_objective(planner_order(g, preds), g),
                      **{r: closure_objective(closure_first(g, preds, r), g) for r in RULES}}
    return {"synthetic": res, "scenarios": scen}


def synthetic_tasks(k: int, n: int, m: int, seed: int, mid_commits: int = 1):
    return [random_task(n, m, random.Random(seed * 997 + n * 10_007 + m * 101 + i), mid_commits=mid_commits)
            for i in range(k)]


# E4: hybrids and sensitivity

HYBRIDS = ["closurefirst+checks2", "closurefirst+prog4", "closurefirst+prog4+checks2", "closurefirst+prog2+checks2"]


def exp_sensitivity(T: int, seed: int, cfg: SimConfig) -> dict:
    pols = ["none", "closurefirst", "closurefirst+prog4+checks2"]
    tasks = synthetic_tasks(T, 14, 4, seed)
    return {f"{pe}/{pm}": run_policies(tasks, pols, SimConfig(**{**cfg.__dict__, "p_err": pe, "p_miss": pm}), seed)
            for pe in (0.03, 0.08, 0.15) for pm in (0.0, 0.1, 0.25)}


def exp_correlated(T: int, seed: int, cfg: SimConfig) -> dict:
    pols = ["none", "closurefirst", "closurefirst+checks2", "closurefirst+prog4+checks2"]
    tasks = synthetic_tasks(T, 14, 4, seed)
    return {str(rho): run_policies(tasks, pols, SimConfig(**{**cfg.__dict__, "p_miss": 0.2, "miss_corr": rho}), seed)
            for rho in (0.0, 0.5, 0.9)}


def exp_length_hybrid(T: int, seed: int, cfg: SimConfig) -> dict:
    pols = BASE_POLICIES + HYBRIDS
    k = max(20, T // 2)
    return {str(n): run_policies(synthetic_tasks(k, n, 4, seed), pols, cfg, seed) for n in (8, 16, 32, 64)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="sim_results")
    ap.add_argument("--trials", type=int, default=400, help="tasks (synthetic) / episodes per scenario")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--quick", action="store_true", help="small run for smoke testing")
    ap.add_argument("--p-err", type=float, default=0.08)
    ap.add_argument("--p-miss", type=float, default=0.1)
    ap.add_argument("--p-replan", type=float, default=0.05)
    ap.add_argument("--experiments", nargs="+", default=["e1", "e2", "e3", "e4"], choices=["e1", "e2", "e3", "e4"])
    args = ap.parse_args()
    T = 40 if args.quick else args.trials
    cfg = SimConfig(p_err=args.p_err, p_miss=args.p_miss, p_replan=args.p_replan)
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "results.json")
    config = cfg.__dict__ | {"trials": T, "seed": args.seed}
    R: dict = {"config": config}
    if set(args.experiments) != {"e1", "e2", "e3", "e4"} and os.path.exists(path):
        R = json.load(open(path))  # merge into the previous run
        old = {k: v for k, v in R["config"].items() if k in config}
        if any(config[k] != v for k, v in old.items()):
            raise SystemExit(f"--experiments subset would merge into results with a different config: {old}")
    t_start = time.time()
    if "e1" in args.experiments:
        print("E1 closure optimality ...", flush=True)
        R["optimality"] = exp_optimality(max(20, T // 4), args.seed)
    if "e2" in args.experiments:
        run_e2(R, T, cfg, args)
    if "e3" in args.experiments:
        run_e3(R, T, cfg, args)
    if "e4" in args.experiments:
        print("E4 hybrids and sensitivity ...", flush=True)
        R["length_hybrid"] = exp_length_hybrid(T, args.seed, cfg)
        R["sensitivity"] = exp_sensitivity(T, args.seed, cfg)
        R["correlated"] = exp_correlated(T, args.seed, cfg)
    R["seconds"] = round(time.time() - t_start, 1)

    json.dump(R, open(path, "w"), indent=1)
    report = render_report(R)
    open(os.path.join(args.out, "report.md"), "w").write(report)
    print(report)
    print(f"\nWrote {args.out}/results.json and report.md ({R['seconds']}s)")


def run_e2(R: dict, T: int, cfg: SimConfig, args):
    print("E2 policy comparison ...", flush=True)
    scen_tasks = list(SCENARIOS.values())
    syn_tasks = synthetic_tasks(T, 14, 4, args.seed)
    reps = max(1, T // len(scen_tasks))
    R["main_scenarios"] = run_policies(scen_tasks, BASE_POLICIES, cfg, args.seed, reps=reps)
    R["per_scenario"] = {name: run_policies([g], BASE_POLICIES, cfg, args.seed, reps=reps)
                         for name, g in SCENARIOS.items()}
    R["main_synthetic"] = run_policies(syn_tasks, BASE_POLICIES, cfg, args.seed)


def run_e3(R: dict, T: int, cfg: SimConfig, args):
    syn_tasks = synthetic_tasks(T, 14, 4, args.seed)
    print("E3 ablations ...", flush=True)
    abl = BASE_POLICIES
    R["reopen"] = {str(pr): run_policies(syn_tasks, ["closurefirst", "closurefirst+noreopen"],
                                         SimConfig(**{**cfg.__dict__, "p_replan": pr}), args.seed)
                   for pr in (0.0, 0.05, 0.15, 0.3)}
    R["noise_miss"] = {str(x): run_policies(syn_tasks, abl, cfg, args.seed, noise=(x, 0.0)) for x in (0.0, 0.1, 0.2, 0.3, 0.4)}
    R["noise_spurious"] = {str(x): run_policies(syn_tasks, abl, cfg, args.seed, noise=(0.0, x)) for x in (0.0, 0.1, 0.2, 0.3, 0.4)}
    k = max(20, T // 2)
    R["length"] = {str(n): run_policies(synthetic_tasks(k, n, 4, args.seed), abl, cfg, args.seed)
                   for n in (8, 16, 32, 64)}
    R["constraints"] = {str(m): run_policies(synthetic_tasks(k, 24, m, args.seed), abl, cfg, args.seed)
                        for m in (2, 4, 8, 12)}
    R["irreversible"] = {str(k_): run_policies(synthetic_tasks(k, 24, 4, args.seed, mid_commits=k_), abl, cfg,
                                               args.seed) for k_ in (0, 1, 2, 3)}
    R["rules_sim"] = {r: run_policies(syn_tasks, ["closurefirst"], cfg, args.seed, rule=r)["closurefirst"] for r in RULES}


# report

def _pct(x):
    return f"{100 * x:.1f}%"


def policy_table(res: dict) -> str:
    lines = ["| policy | success | constraint sat. | verify calls | stale verif. | detect delay | detected | recovery actions | total actions | closure cost |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for p, a in res.items():
        lines.append(f"| {p} | {_pct(a['success'])} ±{100 * a['success_ci']:.1f} | {_pct(a['csr'])} | {a['verifications']:.2f} | "
                     f"{_pct(a['stale_rate'])} | {a['detection_delay']:.2f} | {_pct(a['detected_frac'])} | {a['recovery']:.2f} | "
                     f"{a['actions']:.1f} | {a['objective']:.1f} |")
    return "\n".join(lines)


def sweep_table(sweep: dict, label: str, metrics=("success", "detection_delay", "recovery", "verifications")) -> str:
    policies = list(next(iter(sweep.values())).keys())
    head = f"| {label} | " + " | ".join(f"{p} {m}" for m in metrics for p in policies) + " |"
    lines = [head, "|" + "---|" * (1 + len(policies) * len(metrics))]
    for x, res in sweep.items():
        cells = []
        for m in metrics:
            for p in policies:
                v = res[p][m]
                cells.append(_pct(v) if m in ("success", "csr", "stale_rate") else f"{v:.2f}")
        lines.append(f"| {x} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def render_report(R: dict) -> str:
    c = R["config"]
    out = ["# Constraint Closure Planning: experiment report", "",
           f"Simulation: p_err={c['p_err']} (chance an action breaks a constraint it can change), p_miss={c['p_miss']} "
           f"(verifier false negative), p_replan={c['p_replan']} (unplanned action inserted), "
           f"trials={c['trials']}, seed={c['seed']}.", ""]
    out += ["## E1. Closure optimality (objective / exact optimum, synthetic, 4 constraints)", "",
            "| actions | planner | gain | gain_bonus | ratio | ratio_ls | % optimal (ratio_ls) | worst (ratio_ls) | ms ratio_ls | ms optimal |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in R["optimality"]["synthetic"].items():
        out.append(f"| {n} | {r['planner']['mean_ratio']:.3f} | {r['gain']['mean_ratio']:.3f} | {r['gain_bonus']['mean_ratio']:.3f} | "
                   f"{r['ratio']['mean_ratio']:.3f} | {r['ratio_ls']['mean_ratio']:.3f} | {_pct(r['ratio_ls']['optimal_frac'])} | "
                   f"{r['ratio_ls']['max_ratio']:.3f} | {r['ms']['ratio_ls']:.2f} | {r['ms']['optimal']:.1f} |")
    out += ["", "Scenarios (sum w_c K_c):", "", "| scenario | planner | gain | gain_bonus | ratio | ratio_ls | optimal |", "|---|---|---|---|---|---|---|"]
    for name, s in R["optimality"]["scenarios"].items():
        out.append(f"| {name} | {s['planner']:g} | {s['gain']:g} | {s['gain_bonus']:g} | {s['ratio']:g} | {s['ratio_ls']:g} | {s['optimal']:g} |")
    out += ["", "## E2. none vs closurefirst", "", "### Hand-labeled scenarios (8 tasks)", "", policy_table(R["main_scenarios"]),
            "", "### Synthetic (14 actions, 4 constraints, 1 intermediate irreversible action)", "", policy_table(R["main_synthetic"]),
            "", "### Per scenario (success / verify calls / detection delay)", "",
            "| scenario | " + " | ".join(BASE_POLICIES) + " |", "|---" * (1 + len(BASE_POLICIES)) + "|"]
    for name, res in R["per_scenario"].items():
        out.append(f"| {name} | " + " | ".join(f"{_pct(a['success'])} / {a['verifications']:.1f} / {a['detection_delay']:.2f}"
                                                for a in res.values()) + " |")
    out += ["", "## E3. Ablations", "", "### Dynamic reopening (closurefirst, by replanning rate)", "",
            "| p_replan | success (reopen) | success (no reopen) | stale verif. (reopen) | stale verif. (no reopen) | final violations (reopen) | final violations (no reopen) |",
            "|---|---|---|---|---|---|---|"]
    for pr, res in R["reopen"].items():
        a, b = res["closurefirst"], res["closurefirst+noreopen"]
        out.append(f"| {pr} | {_pct(a['success'])} | {_pct(b['success'])} | {_pct(a['stale_rate'])} | {_pct(b['stale_rate'])} | "
                   f"{a['final_violations']:.3f} | {b['final_violations']:.3f} |")
    out += ["", "### Dependency-graph errors: missed D edges", "", sweep_table(R["noise_miss"], "miss rate", ("success", "verifications")),
            "", "### Dependency-graph errors: spurious D edges", "", sweep_table(R["noise_spurious"], "spurious rate", ("success", "verifications", "detection_delay")),
            "", "### Task length (4 constraints)", "", sweep_table(R["length"], "actions"),
            "", "### Number of constraints (24 actions)", "", sweep_table(R["constraints"], "constraints"),
            "", "### Intermediate irreversible actions (24 actions, 4 constraints)", "",
            sweep_table(R["irreversible"], "irreversible", ("success", "final_violations", "verifications")),
            "", "### ClosureFirst scoring rule (synthetic, simulated)", "",
            "| rule | success | detect delay | recovery | closure cost |", "|---|---|---|---|---|"]
    for r, a in R["rules_sim"].items():
        out.append(f"| {r} | {_pct(a['success'])} | {a['detection_delay']:.2f} | {a['recovery']:.2f} | {a['objective']:.1f} |")
    if "sensitivity" in R:
        out += render_e4(R)
    return "\n".join(out) + "\n"


def render_e4(R: dict) -> list[str]:
    out = ["", "## E4. Hybrids and sensitivity", "",
           "Hybrid variants: `+checksN` checks N times at the closure point; `+progN` adds a progress check every N "
           "writers of a still-open constraint (a pass does not verify it)."]
    out += ["", "### Long tasks with hybrids (4 constraints)", "",
            sweep_table(R["length_hybrid"], "actions", ("success", "verifications")),
            "", "### Sensitivity to p_err / p_miss (synthetic, 14 actions): success (verify calls)", ""]
    pols = list(next(iter(R["sensitivity"].values())).keys())
    out += ["| p_err / p_miss | " + " | ".join(pols) + " |", "|" + "---|" * (1 + len(pols))]
    for key, res in R["sensitivity"].items():
        out.append(f"| {key} | " + " | ".join(f"{_pct(res[p]['success'])} ({res[p]['verifications']:.1f})" for p in pols) + " |")
    out += ["", "### Correlated verifier misses (p_miss = 0.2; miss_corr = chance a re-check repeats the first outcome)", "",
            sweep_table(R["correlated"], "miss_corr", ("success", "verifications"))]
    return out


if __name__ == "__main__":
    main()
