"""Offline comparison of ClosureFirst ordering rules and checkpoint placements on real HAB closure graphs
(the graphs the closurefirst arm generated in earlier runs; no LLM, no GPU).

    python3 scripts/hab_closure_algos.py RUN_DIR [RUN_DIR ...] [--adjust]

Per rule: objective sum w_c K_c, actions moved vs the planner, checkpoints (merged VERIFY runs), VERIFYs placed
after a commit that finalizes them (too late to fix), and graph anomalies (read/navigate actions marked as writers,
commits writing content constraints).
"""
import argparse
import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from constraint_closure.closure import build_schedule
from constraint_closure.graph import COMMIT, NAVIGATE, READ, VERIFY, TaskGraph

RULES = ("planner", "gain", "gain_bonus", "ratio", "ratio_ls", "exact")


def graphs(dirs):
    for d in dirs:
        for p in sorted(glob.glob(f"{d}/closurefirst/*/*/*/pointer.json")):
            rec = json.loads(Path(p).read_text())
            cp = rec.get("closure_plan") or {}
            g = cp.get("graph_before_adjust") or cp.get("graph")
            if g:
                yield rec["task_id"], TaskGraph.from_dict(g)


def schedule_stats(graph: TaskGraph, rule: str) -> dict:
    if rule == "planner":
        s = build_schedule(graph, "none")
        s2 = build_schedule(graph, "closurefirst", "exact", unrelated_in_place=True)
        order = s.order
        # planner order with closure-point VERIFYs: same placement rule, no reordering
        steps = s2.steps if s2.order == order else None
        obj = s.objective
    else:
        s = build_schedule(graph, "closurefirst", rule, unrelated_in_place=True)
        order, steps, obj = s.order, s.steps, s.objective
    out = {"objective": obj, "moved": sum(a != b for a, b in zip(order, [a.id for a in graph.actions]))}
    if steps is not None:
        runs, prev, late = 0, None, 0
        by_id = graph.by_id()
        seen_commit_for = set()
        for st in steps:
            if st.kind == VERIFY and prev != VERIFY:
                runs += 1
            if st.kind == COMMIT:
                seen_commit_for |= {c for c in by_id[st.id].affects}
            prev = st.kind
        # a VERIFY after a commit whose own result it is not: content checked only after finalizing
        commits_done = set()
        for st in steps:
            if st.kind == COMMIT:
                commits_done.add(st.id)
            elif st.kind == VERIFY and commits_done:
                writers = [a.id for a in graph.actions if st.verifies in a.affects]
                if writers and not any(by_id[w].kind == COMMIT for w in writers):
                    late += 1
        out |= {"checkpoints": runs, "late_verifies": late}
    return out


def anomalies(graph: TaskGraph) -> dict:
    ro = sum(len(a.affects) for a in graph.actions if a.kind in (READ, NAVIGATE))
    writers = graph.writers()
    edit_written = {c for c, ws in writers.items() if any(graph.by_id()[w].kind not in (READ, NAVIGATE, COMMIT)
                                                          for w in ws)}
    commit_content = sum(1 for a in graph.actions if a.kind == COMMIT for c in a.affects if c in edit_written)
    return {"ro_edges": ro, "commit_content_edges": commit_content,
            "unwritten": sum(1 for c in graph.constraints if not writers.get(c.id))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--adjust", action="store_true", help="apply hab_pointer.closure.adjust_graph first")
    args = ap.parse_args()
    rows = []
    for tid, g in graphs(args.dirs):
        if args.adjust:
            from hab_pointer.closure import adjust_graph
            g, _ = adjust_graph(g)
        r = {"task": tid, "A": len(g.actions), "C": len(g.constraints), **anomalies(g)}
        for rule in RULES:
            r[rule] = schedule_stats(g, rule)
        rows.append(r)
    print("| task | A | C | ro edges | commit->content | " + " | ".join(RULES) + " |")
    print("|---|---|---|---|---|" + "---|" * len(RULES))
    for r in rows:
        cells = [f"{r[k]['objective']:.0f}/{r[k]['moved']}" for k in RULES]
        print(f"| {r['task']} | {r['A']} | {r['C']} | {r['ro_edges']} | {r['commit_content_edges']} | " + " | ".join(cells) + " |")
    n = len(rows)
    print(f"\nobjective/moved summed over {n} graphs:")
    for k in RULES:
        print(f"  {k:10} objective {sum(r[k]['objective'] for r in rows):7.0f}  graphs reordered "
              f"{sum(r[k]['moved'] > 0 for r in rows)}")
    ck = [r["exact"] for r in rows]
    print(f"exact: checkpoints {sum(c['checkpoints'] for c in ck)}, late verifies (after a commit) "
          f"{sum(c['late_verifies'] for c in ck)}; read/navigate writer edges {sum(r['ro_edges'] for r in rows)}, "
          f"commit->content edges {sum(r['commit_content_edges'] for r in rows)}")


if __name__ == "__main__":
    main()
