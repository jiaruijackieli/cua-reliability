"""HAB graph-generation benchmark: score dependency graphs and the checkpoints they produce against hand-labelled gold
D edges (closure_bench/hab/gold_*.json) on the constraints/actions the closurefirst planner generated in a real run.

Variants
  recorded        the graph the run used (graph_before_adjust), with the run's post-processing (adjust_graph)
  recorded-raw    the same graph without post-processing
  base            fresh stage-2 calls with the shared prompt + adjust_graph (sampling control for "recorded")
  typed           fresh stage-2 calls with HAB_GRAPH_PROMPT (constraint types) + adjust_typed
  typed-keepcommit  the same replies, adjust_typed without the commit-edge rule
Metrics
  D P/R/F1        micro, raw stage-2 edges vs gold
  checks          per constraint, where its checkpoint lands against the GOLD writers, in the order actually run:
                  ok (after its last gold writer and before the next commit), premature (before a gold writer:
                  stale), late (a commit came between: the error is already finalized), missing (never checked; fine
                  for review constraints, which are dropped on purpose), extra = review constraints still checked
  ckpts           checkpoint milestones per task (merged VERIFY runs)

    cd HealthAdminBench && PYTHONPATH=.:../research:../research/vendor .venv/bin/python \
        ../research/scripts/hab_graph_eval.py --gold ../research/closure_bench/hab/gold_dev8.json \
        --runs ../research/testing_results/closurefirst-hab-dev8-20261115 --variants recorded typed --reps 2
"""
import argparse
import glob
import hashlib
import json
import sys
from pathlib import Path

sys.path = [p for p in sys.path if Path(p or ".").resolve() != Path(__file__).resolve().parent]

from constraint_closure.closure import build_schedule
from constraint_closure.graph import COMMIT, NAVIGATE, READ, VERIFY, Constraint, TaskGraph
from constraint_closure.planner import generate_graph
from hab_pointer.closure import HAB_GRAPH_PROMPT, adjust_graph, adjust_typed, constraint_types
from pointer_harness.claude_agents import CLAUDE_MODEL
from pointer_harness.closure_planner import StreamingClaudeClient

SONNET = (3.0, 15.0)  # $/M in, out (estimate; same as hab_closure_plan_audit.py)


def load_graphs(runs, tasks):
    out = {}
    for d in runs:
        for p in glob.glob(f"{d}/closurefirst/*/*/*/pointer.json"):
            rec = json.loads(Path(p).read_text())
            cp = rec.get("closure_plan") or {}
            g = cp.get("graph_before_adjust") or cp.get("graph")
            if g and rec["task_id"] in tasks:
                out[rec["task_id"]] = TaskGraph.from_dict(g)
    return out


def edges(g: TaskGraph) -> set:
    return {(a.id, c) for a in g.actions for c in a.affects}


def gold_graph(g: TaskGraph, gold: dict) -> TaskGraph:
    gg = g.copy()
    for a in gg.actions:
        a.affects = list(gold["D"][a.id])
    return gg


def check_outcomes(sched_graph: TaskGraph, full: TaskGraph, gold: TaskGraph, gold_types: dict) -> dict:
    """Where each constraint of `full` (the plan's constraints) is checked in the schedule of `sched_graph`,
    judged on the gold writers and types: review constraints should not be checked; decision constraints should be
    checked before the first commit; data/result constraints after their last gold writer, and data ones before
    the next commit."""
    s = build_schedule(sched_graph, "closurefirst", "exact", unrelated_in_place=True)
    order = s.order
    pos = {a: i + 1 for i, a in enumerate(order)}
    kinds = {a.id: a.kind for a in full.actions}
    vpos, n_actions, ckpts, prev = {}, 0, 0, None
    for st in s.steps:
        if st.kind == VERIFY:
            vpos[st.verifies] = n_actions
            if prev != VERIFY:
                ckpts += 1
        else:
            n_actions += 1
        prev = st.kind
    commits = [pos[a] for a in order if kinds[a] == COMMIT]
    gw = gold.writers()
    out = {"ok": 0, "premature": 0, "late": 0, "missing": 0, "extra": 0, "ckpts": ckpts}
    for c in full.constraints:
        ws = gw.get(c.id, [])
        t = gold_types[c.id]
        if c.id not in vpos:
            out["missing"] += 0 if t == "review" else 1
            continue
        v = vpos[c.id]
        k = max((pos[w] for w in ws), default=0)
        if t == "review":
            out["extra"] += 1
        elif t == "decision":
            out["late" if commits and v >= min(commits) else "ok"] += 1
        elif v < k:
            out["premature"] += 1
        elif t == "data" and any(k < p <= v for p in commits):
            out["late"] += 1
        else:
            out["ok"] += 1
    return out


def fresh(client, task_id, g: TaskGraph, prompt, cache: Path, rep: int):
    f = cache / f"{task_id}.rep{rep}.json"
    if f.exists():
        d = json.loads(f.read_text())
        return TaskGraph.from_dict(d["graph"]), d["raw"]
    cons = [Constraint(**vars(c)) for c in g.constraints]
    acts = [a.__class__(**{**vars(a), "affects": [], "requires": []}) for a in g.actions]
    n0 = len(client.usage)
    graph, _, raw = generate_graph(client, CLAUDE_MODEL, g.task, cons, acts, derived=True, graph_system=prompt)
    u = client.usage[n0:]
    usd = sum(x.get("input_tokens", 0) * SONNET[0] + x.get("output_tokens", 0) * SONNET[1] for x in u) / 1e6
    f.write_text(json.dumps({"graph": graph.to_dict(), "raw": raw, "usd": usd}, indent=1))
    return graph, raw


def prf(pred: set, gold: set):
    tp = len(pred & gold)
    p = tp / len(pred) if pred else 1.0
    r = tp / len(gold) if gold else 1.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--variants", nargs="+", default=["recorded-raw", "recorded", "typed"])
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--effort", default="high")
    ap.add_argument("--cache", default=str(Path(__file__).resolve().parents[1] / "closure_bench/hab/cache"))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    gold_all = {k: v for k, v in json.loads(Path(args.gold).read_text()).items() if not k.startswith("_")}
    graphs = load_graphs(args.runs, set(gold_all))
    missing = set(gold_all) - set(graphs)
    if missing:
        sys.exit(f"no recorded graph for {sorted(missing)}")
    client = StreamingClaudeClient(effort=args.effort, max_tokens=16000)
    rows, per_task = [], []
    type_hits = [0, 0]
    for variant in args.variants:
        reps = 1 if variant.startswith("recorded") else args.reps
        tot = {"ok": 0, "premature": 0, "late": 0, "missing": 0, "extra": 0, "ckpts": 0}
        P, G, n = set(), set(), 0
        for rep in range(reps):
            for tid, g in sorted(graphs.items()):
                gold = gold_graph(g, gold_all[tid])
                if variant.startswith("recorded"):
                    pred, raw = g, ""
                else:
                    kind = variant.split("-")[0]
                    tag = hashlib.sha1((HAB_GRAPH_PROMPT if kind == "typed" else "base").encode()).hexdigest()[:8]
                    cache = Path(args.cache) / f"{kind}-{args.effort}-{tag}"
                    cache.mkdir(parents=True, exist_ok=True)
                    pred, raw = fresh(client, tid, g, HAB_GRAPH_PROMPT if variant.startswith("typed") else None,
                                      cache, rep)
                if variant == "recorded-raw":
                    sched = pred
                elif variant.startswith("typed"):
                    sched, _ = adjust_typed(pred, constraint_types(raw), commit_rule=variant != "typed-keepcommit")
                else:
                    sched, _ = adjust_graph(pred)
                P |= {(rep, tid) + e for e in edges(pred)}
                G |= {(rep, tid) + e for e in edges(gold)}
                o = check_outcomes(sched, g, gold, gold_all[tid]["types"])
                if variant == "typed":
                    ty = constraint_types(raw)
                    o["type_acc"] = sum(ty.get(c) == t for c, t in gold_all[tid]["types"].items())
                    type_hits[0] += o["type_acc"]
                    type_hits[1] += len(gold_all[tid]["types"])
                per_task.append({"variant": variant, "rep": rep, "task": tid, **o})
                for k in tot:
                    tot[k] += o[k]
                n += 1
        p, r, f = prf(P, G)
        rows.append((variant, reps, p, r, f, {k: v / reps for k, v in tot.items()}, n))
    lines = ["| variant | reps | D P | D R | D F1 | ok | premature | late | missing | review still checked | "
             "ckpts/task |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for v, reps, p, r, f, t, n in rows:
        lines.append(f"| {v} | {reps} | {p:.2f} | {r:.2f} | {f:.2f} | {t['ok']:.1f} | {t['premature']:.1f} | "
                     f"{t['late']:.1f} | {t['missing']:.1f} | {t['extra']:.1f} | {t['ckpts'] * reps / n:.2f} |")
    if type_hits[1]:
        lines.append(f"\ntyped: constraint type accuracy {type_hits[0]}/{type_hits[1]} = {type_hits[0] / type_hits[1]:.2f}")
    usd = sum(json.loads(f.read_text()).get("usd", 0) for f in Path(args.cache).glob("*/*.json"))
    lines.append(f"\nconstraints: {sum(len(g.constraints) for g in graphs.values())} over {len(graphs)} tasks; "
                 f"counts are per pass over the tasks (mean over reps). Stage-2 spend so far (cache): ${usd:.2f}")
    print("\n".join(lines))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text("\n".join(lines) + "\n")
        Path(args.out).with_suffix(".json").write_text(json.dumps(per_task, indent=1))


if __name__ == "__main__":
    main()
