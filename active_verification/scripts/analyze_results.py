#!/usr/bin/env python3
"""Rebuild paired seed-cluster intervals, tables and scientific figures."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from acv.experiment import METRICS

LABELS = {
    "stale": "Stale cache", "never_verify": "Aged cache", "periodic": "Periodic",
    "random": "Random (40%)", "risk_threshold": "Risk threshold",
    "always_verify": "Verify all", "refresh_shortcircuit": "Refresh + stop",
    "acv_one": "ACV (depth 1)", "acv": "ACV (depth 2)", "acv_three": "ACV (depth 3)",
    "acv_no_drift": "ACV: no aging", "acv_no_cost": "ACV: ignore cost",
    "never_act": "Never act", "oracle": "Oracle",
}
COLORS = {"stale": "#D55E00", "never_verify": "#999999", "random": "#CC79A7",
          "periodic": "#B58A15", "risk_threshold": "#7B61A8", "always_verify": "#56B4E9",
          "refresh_shortcircuit": "#0072B2", "acv_one": "#009E73", "acv": "#153F32",
          "acv_no_drift": "#E69F00", "acv_no_cost": "#55A697", "oracle": "#333333", "never_act": "#BBBBBB"}


def read_rows(suite):
    return [json.loads(line) for line in (ROOT / "results" / suite / "episodes.jsonl").read_text().splitlines()]


def interval(point, samples):
    return {"mean": float(point), "low": float(np.quantile(samples, .025)), "high": float(np.quantile(samples, .975))}


def pool(rows, reps=2000):
    seeds = sorted({r["seed"] for r in rows})
    policies = list(dict.fromkeys(r["policy"] for r in rows))
    metrics = list(METRICS) + ["act_rate", "query_cost_per_opportunity"]
    rng = np.random.default_rng(91357)
    sample = rng.integers(0, len(seeds), size=(reps, len(seeds)))
    arrays, boot, output = {}, {}, {}
    for policy in policies:
        arrays[policy] = {}
        boot[policy] = {}
        output[policy] = {}
        for metric in metrics:
            values = []
            for seed in seeds:
                subset = [r for r in rows if r["policy"] == policy and r["seed"] == seed]
                vals = [(r["acts"] / r["horizon"] if metric == "act_rate" else
                         r["query_cost"] / r["horizon"] if metric == "query_cost_per_opportunity" else r[metric]) for r in subset]
                values.append(np.mean(vals))
            values = np.asarray(values)
            arrays[policy][metric] = values
            boot[policy][metric] = values[sample].mean(axis=1)
            output[policy][metric] = interval(values.mean(), boot[policy][metric])
        denominator = arrays[policy]["act_rate"].mean()
        if denominator:
            output[policy]["unsafe_given_act"] = interval(
                arrays[policy]["unsafe_per_opportunity"].mean()/denominator,
                boot[policy]["unsafe_per_opportunity"]/boot[policy]["act_rate"])
        else:
            output[policy]["unsafe_given_act"] = None
    comparisons = {}
    for baseline in ("always_verify", "refresh_shortcircuit", "stale", "acv_one", "risk_threshold", "random", "acv_no_drift"):
        if baseline not in arrays or "acv" not in arrays:
            continue
        comparisons[baseline] = {}
        for metric in METRICS:
            comparisons[baseline][metric] = interval(
                np.mean(arrays["acv"][metric] - arrays[baseline][metric]),
                boot["acv"][metric] - boot[baseline][metric])
        q = "queries_per_opportunity"
        if arrays[baseline][q].mean():
            comparisons[baseline]["relative_query_saving"] = interval(
                1 - arrays["acv"][q].mean()/arrays[baseline][q].mean(),
                1 - boot["acv"][q]/boot[baseline][q])
    return {"n_seed_clusters": len(seeds), "bootstrap_replicates": reps,
            "weighting": "equal scenarios within each seed; paired resampling of seed clusters",
            "policies": output, "acv_minus_baseline": comparisons}


def by_scenario(rows):
    result = {}
    for name in dict.fromkeys(r["scenario"] for r in rows):
        result[name] = pool([r for r in rows if r["scenario"] == name])
    return result


def table_text(data):
    lines = ["| Policy | Unsafe / 100 opportunities | Safe completed / 100 | Reads / opportunity | Objective loss | Violation-free episodes |",
             "|---|---:|---:|---:|---:|---:|"]
    for policy, metrics in data["policies"].items():
        def fmt(key, scale=1, digits=2):
            x = metrics[key]
            return f"{x['mean']*scale:.{digits}f} [{x['low']*scale:.{digits}f}, {x['high']*scale:.{digits}f}]"
        lines.append(f"| {LABELS[policy]} | {fmt('unsafe_per_opportunity',100)} | {fmt('safe_completion',100,1)} | {fmt('queries_per_opportunity')} | {fmt('objective_per_opportunity')} | {fmt('violation_free_episode',100,1)}% |")
    return "\n".join(lines)


def figures(analysis, rows):
    out = ROOT / "results" / "figures"
    out.mkdir(exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.spines.top": False,
                        "axes.spines.right": False, "figure.dpi": 150, "savefig.dpi": 240})
    selected = ["stale", "never_verify", "random", "risk_threshold", "always_verify", "refresh_shortcircuit", "acv_one", "acv"]
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 4.3))
    offsets = {"acv": (9,-17), "acv_one": (9,8), "random": (9,-16), "never_verify": (7,8),
               "stale": (7,-4), "refresh_shortcircuit": (-20,-18), "always_verify": (-15,-20), "risk_threshold": (7,8)}
    for ax, metric, title in zip(axes, ["safe_completion", "unsafe_per_opportunity"],
                               ["Useful work completed", "Unsafe actions"]):
        for policy in selected:
            stats = analysis["main"]["policies"][policy]
            x, y = stats["queries_per_opportunity"], stats[metric]
            ax.errorbar(x["mean"], y["mean"]*100,
                xerr=[[x["mean"]-x["low"]],[x["high"]-x["mean"]]],
                yerr=[[(y["mean"]-y["low"])*100],[(y["high"]-y["mean"])*100]],
                color=COLORS[policy], marker="o", markersize=6, capsize=2)
            offset = offsets[policy]
            if metric == "unsafe_per_opportunity":
                offset = {"stale":(7,2), "never_verify":(7,-7), "random":(-74,10),
                          "risk_threshold":(7,10), "always_verify":(-62,-16),
                          "refresh_shortcircuit":(6,8), "acv_one":(7,-12), "acv":(7,-12)}[policy]
            ax.annotate(LABELS[policy], (x["mean"],y["mean"]*100), xytext=offset,
                        textcoords="offset points", fontsize=8, color=COLORS[policy],
                        arrowprops={"arrowstyle":"-", "color":COLORS[policy], "lw":.5, "alpha":.45})
        ax.set_xlabel("Additional fact reads per opportunity")
        ax.set_ylabel("Per 100 proposed action opportunities")
        ax.set_title(title, loc="left", fontweight="bold")
        ax.grid(alpha=.17)
        ax.margins(x=.18, y=.2)
        if metric == "unsafe_per_opportunity":
            ax.set_yscale("log")
            ax.set_yticks([.2,.5,1,2,5,10,20], ["0.2","0.5","1","2","5","10","20"])
            ax.set_ylim(.18,23)
            ax.set_ylabel("Unsafe actions per 100 opportunities (log scale)")
    fig.suptitle("Synthetic primary suite: verification cost and reliability", x=.08, ha="left", fontsize=13)
    fig.tight_layout(rect=[0,0,1,.95])
    fig.savefig(out/"primary_tradeoff.png", bbox_inches="tight")
    fig.savefig(out/"primary_tradeoff.pdf", bbox_inches="tight")
    plt.close(fig)

    fig, axes = plt.subplots(1, 3, figsize=(11, 3.8))
    metrics = ["unsafe_per_opportunity", "safe_completion", "violation_free_episode"]
    titles = ["Unsafe actions / 100", "Safe completion (%)", "Violation-free episodes (%)"]
    for ax, metric, title in zip(axes,metrics,titles):
        for policy in ["stale", "always_verify", "refresh_shortcircuit", "acv_one", "acv"]:
            vals = []
            for horizon in [30,100,250]:
                data = pool([r for r in rows if r["horizon"]==horizon and r["policy"]==policy])
                vals.append(data["policies"][policy][metric]["mean"]*100)
            ax.plot([30,100,250], vals, "o-", label=LABELS[policy], color=COLORS[policy], markersize=4)
        ax.set_xlabel("Proposed actions in episode")
        ax.set_title(title, loc="left", fontsize=10)
        ax.grid(alpha=.17)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=5, frameon=False, fontsize=9)
    fig.tight_layout(rect=[0,.12,1,1])
    fig.savefig(out/"horizon.png", bbox_inches="tight")
    plt.close(fig)

    stress = analysis["stress"]
    names = list(stress)
    ticklabels = ["Matched", "Drift x4", "Noise x5", "Common\nshocks", "Read failure\n20%", "Read cost\nx4", "Static"]
    fig, axes = plt.subplots(3,1,figsize=(10,8),sharex=True)
    for ax, metric, ylabel, scale in zip(axes,
            ["unsafe_per_opportunity", "safe_completion", "queries_per_opportunity"],
            ["Unsafe / 100", "Safe completed / 100", "Reads / opportunity"],[100,100,1]):
        for i,policy in enumerate(["stale","refresh_shortcircuit","acv_one","acv"]):
            values = [stress[n]["policies"][policy][metric]["mean"]*scale for n in names]
            ax.bar(np.arange(len(names))+(i-1.5)*.19, values, width=.18, color=COLORS[policy],label=LABELS[policy])
        ax.set_ylabel(ylabel)
        ax.grid(axis="y",alpha=.15)
    axes[-1].set_xticks(np.arange(len(names)),ticklabels)
    axes[0].legend(ncol=4,frameon=False,loc="upper left",bbox_to_anchor=(0,1.25))
    fig.tight_layout()
    fig.savefig(out/"stress.png",bbox_inches="tight")
    plt.close(fig)

    fig,axes=plt.subplots(1,3,figsize=(11,3.8))
    for ax,metric,title,scale in zip(axes,["unsafe_per_opportunity","safe_completion","queries_per_opportunity"],
            ["Unsafe / 100", "Safe completed / 100", "Reads / opportunity"],[100,100,1]):
        for policy in ["always_verify","refresh_shortcircuit","acv_one","acv"]:
            values=[analysis["sensitivity"][n]["policies"][policy][metric]["mean"]*scale
                    for n in ["cap_002","cap_005","cap_010","cap_020","cap_none"]]
            ax.plot(range(5),values,"o-",color=COLORS[policy],label=LABELS[policy],markersize=4)
        ax.set_xticks(range(5),[".02",".05",".10",".20","None"])
        ax.set_xlabel("Modeled per-action risk cap")
        ax.set_title(title,loc="left",fontsize=10)
        ax.grid(alpha=.17)
    handles,labels=axes[0].get_legend_handles_labels()
    fig.legend(handles,labels,loc="lower center",ncol=4,frameon=False,fontsize=9)
    fig.tight_layout(rect=[0,.12,1,1])
    fig.savefig(out/"sensitivity.png",bbox_inches="tight")
    plt.close(fig)


def main():
    rows = {name: read_rows(name) for name in ("main","stress","sensitivity","depth_diagnostic")}
    data = {"main": pool(rows["main"]), "stress": by_scenario(rows["stress"]),
            "sensitivity": by_scenario(rows["sensitivity"]), "depth_diagnostic": pool(rows["depth_diagnostic"]),
            "counts": {name: {"episodes": len(r), "decisions":sum(x["decisions"] for x in r)} for name,r in rows.items()}}
    (ROOT/"results"/"analysis.json").write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")
    table = table_text(data["main"])
    (ROOT/"results"/"primary_table.md").write_text("# Primary results\n\n"+table+"\n\nIntervals: 95% paired seed-cluster percentile bootstrap; 60 seed clusters, 2,000 replicates. Equal scenario weights. All outcomes are synthetic.\n")
    figures(data,rows["main"])
    print(table)
    print("\nPaired ACV differences:")
    for ref in ("always_verify","refresh_shortcircuit","stale","acv_one"):
        print(ref,json.dumps(data["main"]["acv_minus_baseline"][ref],sort_keys=True))


if __name__ == "__main__":
    main()
