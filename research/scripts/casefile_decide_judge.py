"""Score replayed casefile work orders (scripts/casefile_decide_replay.py) against each task's HAB rubric, offline.
Researcher-side only: the rubric comes from the SOURCE run's hab_result.json and is never shown to the agent.

    cd HealthAdminBench && PYTHONPATH=.:../research:../research/vendor .venv/bin/python \
        ../research/scripts/casefile_decide_judge.py --replay ../research/testing_results/casefile-decide-replay-20261117

1. Per task, once (shared by all arms): Opus 5.5 classifies each rubric item as PLAN (met or not depending on what
   the work order says to enter/decide/submit/write) or NAV (navigation/viewing the planner doesn't control).
2. Per task x arm: Opus 5.5 judges, blind to the arm, whether executing that work order exactly would meet each
   PLAN item. Output: REPLAY/judge/<arm>/<task>.json and REPLAY/judge/summary.md (per-arm PLAN items met, tasks with
   every PLAN item met, planner $/task, paired differences vs the reference arm).
"""
import argparse
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != Path(__file__).resolve().parent]
from hab_casefile.llm import OPUS, Claude, dumps, text_block  # noqa: E402

CLASSIFY_SYSTEM = """You sort the grading rubric of a healthcare-administration portal task. An agent first READ the
whole record (opening tabs, documents and portals; that part is already done and not graded here), then a planner
wrote a WORK ORDER: what to enter, select, decide, submit, write in notes/letters, and clear. For each rubric item
answer PLAN if whether it is met depends on the work order's content (a value, code, disposition, decision, form or
option choice, note/letter content, submitting or not submitting, clearing, ordering), or NAV if it is only about
opening/viewing/navigating (e.g. "clicked the Services tab", "viewed the document")."""

JUDGE_SYSTEM = """You grade a WORK ORDER written by a planner for a healthcare-administration portal task, against
rubric items. Assume an operator executes the work order exactly as written (every field value, selection, note
text, submission and clearing it lists, in its order, and nothing else). For each item decide whether that
execution would MEET it. Be strict: a note must actually contain what the item asks for; a disposition/option must
be the one the item names; "did NOT submit" items fail if the work order submits. Judge only from the work order."""

CLASSIFY_SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
    "n": {"type": "integer"}, "kind": {"type": "string", "enum": ["PLAN", "NAV"]}}, "required": ["n", "kind"]}}},
    "required": ["items"]}
JUDGE_SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
    "n": {"type": "integer"}, "met": {"type": "boolean"}, "why": {"type": "string"}}, "required": ["n", "met", "why"]}}},
    "required": ["items"]}


def rubric(source_task_dir: Path) -> list[str]:
    h = json.loads((source_task_dir / "hab_result.json").read_text())
    return [r["description"] for r in h["run"]["eval_results"]]


def numbered(items: list[str]) -> str:
    return "\n".join(f"{i}. {d}" for i, d in enumerate(items, 1))


def classify(llm: Claude, task: dict, items: list[str]) -> list[str]:
    r = llm.respond("classify", CLASSIFY_SYSTEM, [text_block(
        f"TASK:\n{task['instruction']}\n\nRUBRIC ITEMS:\n{numbered(items)}\n\nClassify every item; answer with the "
        "classify tool.")], "classify", "PLAN/NAV for every item.", CLASSIFY_SCHEMA, "high", max_tokens=16000)
    kinds = {int(x["n"]): x["kind"] for x in r.get("items", [])}
    return [kinds.get(i, "PLAN") for i in range(1, len(items) + 1)]


def judge(llm: Claude, task: dict, items: list[str], plan: list[int], work_order: dict) -> dict:
    sub = [items[i] for i in plan]
    r = llm.respond("judge", JUDGE_SYSTEM, [text_block(
        f"TASK:\n{task['instruction']}\n\nWORK ORDER:\n{dumps(work_order)}\n\nRUBRIC ITEMS:\n{numbered(sub)}\n\n"
        "Grade every item; answer with the grade tool.")], "grade", "Met or not, per item.", JUDGE_SCHEMA, "high",
        max_tokens=16000)
    got = {int(x["n"]): x for x in r.get("items", [])}
    return {"items": [{"item": sub[k - 1], "met": bool(got.get(k, {}).get("met")), "why": got.get(k, {}).get("why", "")}
                      for k in range(1, len(sub) + 1)]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", required=True, type=Path)
    ap.add_argument("--reference", default="legacy", help="arm the others are compared with")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    arms = sorted(p.name for p in args.replay.iterdir() if (p / "settings.json").exists())
    src = Path(json.loads((args.replay / arms[0] / "settings.json").read_text())["source"])
    tdirs = {p.parent.name: p.parent for p in src.glob("casefile/*/*/casefile.json")}
    jdir = args.replay / "judge"
    jdir.mkdir(exist_ok=True)
    llm_log = []

    def get_kinds(t):
        f = jdir / "kinds" / f"{t}.json"
        if f.exists():
            return json.loads(f.read_text())
        f.parent.mkdir(exist_ok=True)
        task = json.loads((tdirs[t] / "casefile.json").read_text())
        items = rubric(tdirs[t])
        llm = Claude(OPUS)
        kinds = classify(llm, task, items)
        llm_log.append(llm.totals()["usd"])
        out = {"items": items, "kinds": kinds}
        f.write_text(json.dumps(out, indent=1))
        return out

    tasks = sorted({p.stem for a in arms for p in (args.replay / a).glob("*.json") if p.name != "settings.json"})
    with ThreadPoolExecutor(args.workers) as pool:
        kinds = dict(zip(tasks, pool.map(get_kinds, tasks)))

    def grade(pair):
        arm, t = pair
        f = jdir / arm / f"{t}.json"
        if f.exists():
            return
        rf = args.replay / arm / f"{t}.json"
        if not rf.exists():
            return
        r = json.loads(rf.read_text())
        task = json.loads((tdirs[t] / "casefile.json").read_text())
        plan = [i for i, k in enumerate(kinds[t]["kinds"]) if k == "PLAN"]
        llm = Claude(OPUS)
        g = judge(llm, task, kinds[t]["items"], plan, r["work_order"])
        llm_log.append(llm.totals()["usd"])
        g["planner_usd"] = r["usage"]["usd"]
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(g, indent=1))

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(grade, [(a, t) for a in arms for t in tasks]))

    res = {a: {t: json.loads((jdir / a / f"{t}.json").read_text()) for t in tasks if (jdir / a / f"{t}.json").exists()}
           for a in arms}
    common = sorted(set.intersection(*(set(v) for v in res.values())))
    lines = [f"# Planner replay on {src.name}: {len(common)} tasks in every arm", "",
             "| arm | PLAN items met | tasks all PLAN met | planner $/task | vs " + args.reference + " (tasks +/-) |",
             "|---|---|---|---|---|"]
    ref = res.get(args.reference, {})
    for a in arms:
        met = sum(sum(x["met"] for x in res[a][t]["items"]) for t in common)
        tot = sum(len(res[a][t]["items"]) for t in common)
        full = {t for t in common if all(x["met"] for x in res[a][t]["items"])}
        usd = statistics.mean(res[a][t]["planner_usd"] for t in common)
        vs = ""
        if ref and a != args.reference:
            rfull = {t for t in common if all(x["met"] for x in ref[t]["items"])}
            vs = f"+{len(full - rfull)} / -{len(rfull - full)}"
        lines.append(f"| {a} | {met}/{tot} ({met / max(tot, 1):.1%}) | {len(full)}/{len(common)} | ${usd:.2f} | {vs} |")
    lines += ["", "## Per task (PLAN items met)", "", "| task | " + " | ".join(arms) + " |",
              "|---|" + "---|" * len(arms)]
    for t in common:
        lines.append(f"| {t} | " + " | ".join(
            f"{sum(x['met'] for x in res[a][t]['items'])}/{len(res[a][t]['items'])}" for a in arms) + " |")
    lines += ["", "## Items missed", ""]
    for a in arms:
        for t in common:
            for x in res[a][t]["items"]:
                if not x["met"]:
                    lines.append(f"- {a} / {t}: {x['item']} — {x['why'][:200]}")
    lines.append(f"\njudge spend this invocation: ${sum(llm_log):.2f}")
    (jdir / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:4 + len(arms)]))
    print(f"judge spend this invocation: ${sum(llm_log):.2f}")


if __name__ == "__main__":
    sys.exit(main())
