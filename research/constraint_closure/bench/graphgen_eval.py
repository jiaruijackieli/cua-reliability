"""ClosureBench: score LLM dependency-graph generators against the gold scenario graphs.

For each scenario the LLM gets the task, constraints and actions (descriptions only) and must produce the
prerequisite graph and D(a, c) - exactly stage 2 of the agent's planner. Scores (graph-only, no simulation):
  * D edge precision / recall / F1, per scenario (macro) and pooled over all edges (micro)
  * prerequisite precision / recall / F1 on the transitive closure (A1->A2->A3 counts A1->A3)
  * complete writers: share of constraints for which every gold writer is predicted
  * premature closures: share of constraints whose closure point K_c on the predicted graph comes before
    the gold one in the listed action order (verifying there would go stale)
  * exact D: share of scenarios whose predicted D equals the gold D

    cd research && PYTHONPATH=.:../OSWorld uv run --project ../OSWorld python -m constraint_closure.bench \
        --models Qwen3.8-27B --base-url http://127.0.0.1:8000/v1 --out closure_bench \
        --variants base union3 vote3 union5 review union3+review

--models are served model names on the OpenAI-compatible endpoint (vLLM on the GPU host). Claude stays
available with --api-provider bedrock|anthropic|vertex and Claude model names.

Variants: base (one sample), unionK (D edges from any of K samples), voteK (D edges in a majority of K
samples), +review (a second LLM pass that only adds missing D edges), derived / +derived (the generator also
lists copy/summary relations between constraints; derived constraints get their sources' writers). Every sample and review is cached.
Caveat: the 8 scenarios are both the development and the evaluation set; a held-out labeled set is
needed before claiming the review prompt generalizes.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
from statistics import mean

from ..graph import Action, TaskGraph, ancestors, build_precedence, closure_points
from ..planner import OPENAI_PROVIDER, generate_graph, make_client, merge_graphs, model_id_for, review_graph
from .scenarios import SCENARIOS


def _prf(tp: int, n_pred: int, n_gold: int) -> dict:
    p = tp / n_pred if n_pred else (1.0 if not n_gold else 0.0)
    r = tp / n_gold if n_gold else 1.0
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0}


def prf(pred: set, gold: set) -> dict:
    return _prf(len(pred & gold), len(pred), len(gold))


def reach(graph: TaskGraph) -> set[tuple[str, str]]:
    preds = build_precedence(TaskGraph(constraints=[], actions=graph.actions)).preds
    return {(p, a) for a in preds for p in ancestors(a, preds)}


def blank(graph: TaskGraph) -> list[Action]:
    return [Action(id=a.id, description=a.description, kind=a.kind) for a in graph.actions]


def _cached(path: str, make) -> TaskGraph:
    if os.path.exists(path):
        return TaskGraph.from_dict(json.load(open(path)))
    g = make()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(g.to_dict(), open(path, "w"), indent=1)
    return g


def predict(client, model_id: str, model: str, name: str, gold: TaskGraph, variant: str, cache_dir: str) -> TaskGraph:
    toks = variant.split("+")
    derived = "derived" in toks

    def sample(i: int) -> TaskGraph:
        def make():
            g, _, _ = generate_graph(client, model_id, gold.task, copy.deepcopy(gold.constraints), blank(gold),
                                     derived=derived)
            return g
        g = _cached(os.path.join(cache_dir, f"graph-{model}-{name}" + ("-derived" if derived else "")
                                 + (f"-s{i}" if i else "") + ".json"), make)
        g.constraints = copy.deepcopy(gold.constraints)  # gates come from the planner stage: keep the gold ones
        return g

    review = "review" in toks
    base = next((t for t in toks if t not in ("review", "derived")), "base")
    if base == "base":
        pred = sample(0)
    else:
        k = int(base[5:] if base.startswith("union") else base[4:])
        pred = merge_graphs([sample(i) for i in range(k)], 1 if base.startswith("union") else k // 2 + 1)
        pred.task = gold.task
    if review:
        unreviewed = pred
        pred = _cached(os.path.join(cache_dir, f"graph-{model}-{name}-{base}" + ("-derived" if derived else "")
                                    + "-review.json"),
                       lambda: review_graph(client, model_id, unreviewed)[0])
        pred.constraints = copy.deepcopy(gold.constraints)
    return pred


def closure_scores(pred: TaskGraph, gold: TaskGraph) -> dict:
    """Per-constraint consequences of D errors, in the listed (gold-legal) action order."""
    order = gold.action_ids()
    k_pred, k_gold = closure_points(order, pred), closure_points(order, gold)
    w_pred, w_gold = pred.writers(order), gold.writers(order)
    cids = gold.constraint_ids()
    return {"complete_writers": mean(set(w_gold[c]) <= set(w_pred[c]) for c in cids),
            "premature_closures": mean(k_pred[c] < k_gold[c] for c in cids)}


def score(pred: TaskGraph, gold: TaskGraph) -> dict:
    pd, gd = pred.edges(), gold.edges()
    return {"D": prf(pd, gd), "prereq": prf(reach(pred), reach(gold)), **closure_scores(pred, gold),
            "exact_D": pd == gd, "D_counts": {"tp": len(pd & gd), "pred": len(pd), "gold": len(gd)},
            "missed_D": sorted(gd - pd), "spurious_D": sorted(pd - gd)}


def eval_model(model: str, provider: str, cache_dir: str, variant: str = "base", base_url: str = None,
               thinking: bool = True) -> dict:
    client = make_client(provider, base_url=base_url, enable_thinking=thinking)
    model_id = model_id_for(provider, model)
    if provider == OPENAI_PROVIDER and not thinking:
        model += "-nothink"  # its own cache entries and result row
    rows = []
    for name, gold in SCENARIOS.items():
        pred = predict(client, model_id, model, name, gold.copy(), variant, cache_dir)
        rows.append({"scenario": name, **score(pred, gold)})
    micro = _prf(*(sum(x["D_counts"][k] for x in rows) for k in ("tp", "pred", "gold")))
    agg = {
        "D_precision": mean(x["D"]["precision"] for x in rows), "D_recall": mean(x["D"]["recall"] for x in rows),
        "D_f1": mean(x["D"]["f1"] for x in rows), "D_f1_micro": micro["f1"],
        "prereq_precision": mean(x["prereq"]["precision"] for x in rows),
        "prereq_recall": mean(x["prereq"]["recall"] for x in rows),
        "prereq_f1": mean(x["prereq"]["f1"] for x in rows),
        "complete_writers": mean(x["complete_writers"] for x in rows),
        "premature_closures": mean(x["premature_closures"] for x in rows),
        "exact_D": mean(x["exact_D"] for x in rows),
    }
    return {"model": model, "variant": variant, "aggregate": agg, "scenarios": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["Qwen3.8-27B"])
    ap.add_argument("--api-provider", default=OPENAI_PROVIDER,
                    choices=[OPENAI_PROVIDER, "bedrock", "anthropic", "vertex"])
    ap.add_argument("--base-url", default=None, help="OpenAI-compatible endpoint (default $OPENAI_BASE_URL)")
    ap.add_argument("--no-thinking", action="store_true", help="open models: disable the <think> phase")
    ap.add_argument("--out", default="closure_bench")
    ap.add_argument("--variants", nargs="+", default=["base"])
    args = ap.parse_args()
    results = [eval_model(m, args.api_provider, os.path.join(args.out, "llm_cache"), v, args.base_url,
                          not args.no_thinking)
               for m in args.models for v in args.variants]
    os.makedirs(args.out, exist_ok=True)
    json.dump(results, open(os.path.join(args.out, "graphgen.json"), "w"), indent=1)
    lines = ["| model | variant | D P | D R | D F1 | D F1 (micro) | prereq P | prereq R | prereq F1 | "
             "complete writers | premature closures | exact D |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        a = r["aggregate"]
        lines.append(f"| {r['model']} | {r['variant']} | {a['D_precision']:.2f} | {a['D_recall']:.2f} | {a['D_f1']:.2f} | "
                     f"{a['D_f1_micro']:.2f} | {a['prereq_precision']:.2f} | {a['prereq_recall']:.2f} | "
                     f"{a['prereq_f1']:.2f} | {a['complete_writers']:.2f} | {a['premature_closures']:.2f} | "
                     f"{a['exact_D']:.2f} |")
    table = "\n".join(lines)
    open(os.path.join(args.out, "graphgen.md"), "w").write(table + "\n")
    print(table)


if __name__ == "__main__":
    main()
