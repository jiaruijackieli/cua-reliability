#!/usr/bin/env python3
"""Build the adaptive-planner report from the saved measurements."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from analyze_results import pool, METRICS

LABELS = {
    "refresh_shortcircuit": "Refresh + stop", "acv_one": "Bundle depth 1",
    "acv": "Bundle depth 2", "acv_three": "Bundle depth 3",
    "acv_adaptive_two": "Adaptive depth 2", "acv_adaptive": "Adaptive full",
    "acv_no_cost": "Bundle: ignore cost", "never_act": "Never act", "oracle": "Oracle",
}
COMPARISONS = (("acv_adaptive", "refresh_shortcircuit"), ("acv_adaptive", "acv"),
               ("acv_adaptive_two", "acv"))


def analyze(rows):
    policies = list(dict.fromkeys(r["policy"] for r in rows))
    seeds = sorted({r["seed"] for r in rows})
    scenarios = sorted({r["scenario"] for r in rows})
    keys = {(r["policy"], r["seed"], r["scenario"]) for r in rows}
    if len(keys) != len(rows) or len(rows) != len(policies) * len(seeds) * len(scenarios):
        raise ValueError("Analysis requires a complete paired policy/seed/scenario design")
    result = pool(rows)
    # Re-use exactly the seed-resampling scheme used by the marginal estimates.
    sample = np.random.default_rng(91357).integers(0, len(seeds), size=(2000, len(seeds)))
    groups = {(policy, seed): [r for r in rows if r["policy"] == policy and r["seed"] == seed]
              for policy in policies for seed in seeds}
    arrays = {policy: {metric: np.array([np.mean([r[metric] for r in groups[policy, seed]])
                                        for seed in seeds]) for metric in METRICS} for policy in policies}
    differences = {}
    for target, baseline in COMPARISONS:
        comparison = {}
        for metric in METRICS:
            delta = arrays[target][metric] - arrays[baseline][metric]
            low, high = np.quantile(delta[sample].mean(axis=1), [.025, .975])
            comparison[metric] = dict(mean=float(delta.mean()), low=float(low), high=float(high))
        q = "queries_per_opportunity"
        denom = arrays[baseline][q]
        if denom.mean() > 0:
            saving = 1 - arrays[target][q][sample].mean(axis=1) / denom[sample].mean(axis=1)
            low, high = np.quantile(saving, [.025, .975])
            comparison["relative_query_saving"] = dict(
                mean=float(1 - arrays[target][q].mean()/denom.mean()), low=float(low), high=float(high))
        differences[f"{target}_minus_{baseline}"] = comparison
    result["adaptive_comparisons"] = differences
    result["episodes"] = len(rows)
    result["opportunities"] = sum(r["decisions"] for r in rows)
    return result


def fmt(value, scale=1, digits=3):
    return f"{value['mean']*scale:.{digits}f} [{value['low']*scale:.{digits}f}, {value['high']*scale:.{digits}f}]"


def figures(data, out):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": 200})
    selected = ["refresh_shortcircuit", "acv", "acv_three", "acv_adaptive_two", "acv_adaptive"]
    colors = ["#6C757D", "#547AA5", "#8D6AB8", "#3A9D8F", "#145448"]
    fig, axes = plt.subplots(2, 2, figsize=(11, 6.5))
    for ax, metric, title, scale in zip(axes.flat,
            ["objective_per_opportunity", "queries_per_opportunity", "safe_completion", "unsafe_per_opportunity"],
            ["Objective loss per opportunity", "Reads per opportunity", "Safe actions per 100 opportunities",
             "Unsafe actions per 100 opportunities"], [1, 1, 100, 100]):
        for y, (policy, color) in enumerate(zip(selected, colors)):
            estimate = data["policies"][policy][metric]
            ax.errorbar(estimate["mean"] * scale, y,
                        xerr=[[(estimate["mean"] - estimate["low"]) * scale],
                              [(estimate["high"] - estimate["mean"]) * scale]],
                        fmt="o", color=color, markersize=7, capsize=3)
        ax.set_yticks(range(len(selected)), [LABELS[p] for p in selected])
        ax.invert_yaxis()
        ax.set_title(title, loc="left", fontsize=11, pad=12)
        ax.grid(axis="x", alpha=.2)
        ax.set_ylim(len(selected) - .5, -.5)
    fig.suptitle("Adaptive verification: fresh seeds, same synthetic generator", x=.025, ha="left", fontsize=14)
    fig.text(.025, .012, "60 matched seed clusters · 95% paired seed-cluster bootstrap intervals · Model assumptions remain synthetic", fontsize=9)
    fig.tight_layout(rect=[0, .04, 1, .94], h_pad=2)
    fig.savefig(out / "adaptive_comparison.png", bbox_inches="tight")
    plt.close(fig)

    scaling = json.loads((ROOT / "results/planner_scaling/summary.json").read_text())
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.3))
    for method, label, color in [("bundle2", "Bundle depth 2", colors[1]),
                                 ("bundle3", "Bundle depth 3", colors[2]),
                                 ("adaptive2", "Adaptive depth 2", colors[3]),
                                 ("adaptive_full", "Adaptive full", colors[4])]:
        subset = [r for r in scaling if r["method"] == method]
        counts = [r["predicates"] for r in subset]
        axes[0].plot(counts, [r["median_ms"] for r in subset], "o-", color=color, label=label)
        axes[1].plot(counts, [r["mean_model_loss"] for r in subset], "o-", color=color, label=label)
    axes[0].set_yscale("log")
    axes[0].set_ylabel("Median measured planner latency (ms; log scale)")
    axes[1].set_ylabel("Mean modeled objective at root belief")
    for ax in axes:
        ax.set_xlabel("Available predicates")
        ax.set_xticks(range(2, 7))
        ax.grid(alpha=.2)
    axes[1].legend(frameon=False, fontsize=8)
    fig.suptitle("Exact search buys lower modeled loss with more computation", x=.06, ha="left", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, .93])
    fig.savefig(out / "planner_scaling.png", bbox_inches="tight")
    plt.close(fig)


def main():
    out = ROOT / "results/adaptive_report"
    out.mkdir(parents=True, exist_ok=True)
    raw = {name: ROOT / f"results/{name}/episodes.jsonl" for name in ("adaptive_validation", "adaptive_stress")}
    rows = {name: [json.loads(line) for line in path.read_text().splitlines()] for name, path in raw.items()}
    primary = analyze(rows["adaptive_validation"])
    stress_rows = rows["adaptive_stress"]
    stress = {name: analyze([r for r in stress_rows if r["scenario"] == name])
              for name in dict.fromkeys(r["scenario"] for r in stress_rows)}
    data = dict(validation=primary, stress=stress)
    (out / "analysis.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    figures(primary, out)
    lines = ["# Adaptive verification: generated technical measurements", "",
             f"Validation: {primary['episodes']:,} episodes and {primary['opportunities']:,} opportunities. "
             f"Stress: {len(stress_rows):,} episodes and {sum(r['decisions'] for r in stress_rows):,} opportunities.", "",
             "All episodes use the existing synthetic binary-state generator. The new seeds test the added policy "
             "on fresh randomness; domain transfer, LLM behavior, and real application safety are unmeasured.", "",
             "## Validation measurements", "",
             "| Policy | Unsafe / 100 | Safe / 100 | Reads / opportunity | Objective loss |",
             "|---|---:|---:|---:|---:|"]
    for policy, values in primary["policies"].items():
        lines.append(f"| {LABELS[policy]} | {fmt(values['unsafe_per_opportunity'],100,2)} | "
                     f"{fmt(values['safe_completion'],100,2)} | {fmt(values['queries_per_opportunity'])} | "
                     f"{fmt(values['objective_per_opportunity'])} |")
    lines += ["", "Intervals use 2,000 paired seed-cluster percentile bootstrap resamples of 60 seeds, "
              "with equal weight for each of the nine scenarios within a seed. They describe generator variability.", "",
              "## Paired differences", "",
              "Each row subtracts the named baseline. Negative objective/read differences and positive safe "
              "completion differences favor the first policy. Unsafe and safe differences are percentage points.", "",
              "| Comparison | Objective difference | Safe difference | Unsafe difference | Relative read reduction |",
              "|---|---:|---:|---:|---:|"]
    for (target, baseline), comparison in zip(COMPARISONS, primary["adaptive_comparisons"].values()):
        lines.append(f"| {LABELS[target]} − {LABELS[baseline]} | {fmt(comparison['objective_per_opportunity'])} | "
                     f"{fmt(comparison['safe_completion'],100,2)} | {fmt(comparison['unsafe_per_opportunity'],100,2)} | "
                     f"{fmt(comparison['relative_query_saving'],100,2)}% |")
    lines += ["", "![Adaptive validation measurements](adaptive_comparison.png)", "", "## Stress measurements", "",
              "| Scenario | Policy | Unsafe / 100 | Safe / 100 | Reads | Objective |", "|---|---|---:|---:|---:|---:|"]
    for name, result in stress.items():
        for policy, values in result["policies"].items():
            lines.append(f"| {name} | {LABELS[policy]} | {values['unsafe_per_opportunity']['mean']*100:.2f} | "
                         f"{values['safe_completion']['mean']*100:.2f} | {values['queries_per_opportunity']['mean']:.3f} | "
                         f"{values['objective_per_opportunity']['mean']:.3f} |")
    lines += ["", "Full stress intervals and paired differences are in [analysis.json](analysis.json). "
              "Shocks change both dependence and marginals; transient failures are unmodeled. "
              "No result constitutes a real-world safety guarantee.", "", "## Planner cost", "",
              "![Planner latency and modeled loss](planner_scaling.png)", "",
              "Measurements use 60 saved synthetic belief sets (12 per predicate count), with three calls "
              "per case and randomized method order. They measure solver calls, not end-to-end agent time. "
              "Exact search is exponential and full-depth optimality only applies to the stated single-opportunity model.", "",
              "See [raw timing cases](../planner_scaling/cases.jsonl) "
              "and [specification](../../docs/adaptive_validation.md)."]
    (out / "report.md").write_text("\n".join(lines) + "\n")
    inputs = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in [*raw.values(), ROOT / "results/planner_scaling/summary.json",
                        ROOT / "scripts/analyze_adaptive.py", ROOT / "scripts/analyze_results.py"]}
    (out / "manifest.json").write_text(json.dumps(dict(created_utc=datetime.now(timezone.utc).isoformat(),
                                                      input_sha256=inputs), indent=2) + "\n")
    print("\n".join(lines[:33]))


if __name__ == "__main__":
    main()
