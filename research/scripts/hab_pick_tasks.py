"""Seeded, stratified draw of HealthAdminBench v3 tasks -> research/hab_pointer10.json.

    python research/scripts/hab_pick_tasks.py [--seed 20261111]

Per task type (proportional to the 60/60/15 split): prior_auth 4 and appeals_denials 4 (one easy, one medium, one hard,
plus one more from the type's remaining tasks), dme 2 (two different difficulties). All v3 tasks are feasible.
closurefirst dev split: --within research/hab_dev30.json --exclude research/hab_pointer10.json --no-extra
--seed 20261115 --out research/hab_dev8.json (3+3+2 tasks of dev30 outside the pointer10 draw; test105 stays held out).
"""
import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / "HealthAdminBench/benchmark/v3/tasks"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261111)
    ap.add_argument("--out", default=str(ROOT / "research/hab_pointer10.json"))
    ap.add_argument("--exclude", nargs="*", default=[], help="task files (JSON with 'tasks') whose tasks are left out")
    ap.add_argument("--within", help="task file (JSON with 'tasks'): draw only from its tasks")
    ap.add_argument("--no-extra", action="store_true", help="no 4th task per type for prior_auth / appeals_denials")
    args = ap.parse_args()
    within = set(json.loads(Path(args.within).read_text())["tasks"]) if args.within else None
    excluded = {t for f in args.exclude for t in json.loads(Path(f).read_text())["tasks"]}
    rng = random.Random(args.seed)
    by = {}
    for f in sorted(TASKS.glob("*/*.json")):
        t = json.loads(f.read_text())
        rel = str(f.relative_to(ROOT / "HealthAdminBench"))
        if rel in excluded or (within is not None and rel not in within):
            continue
        by.setdefault(f.parent.name, {}).setdefault(t["difficulty"], []).append(f.relative_to(ROOT / "HealthAdminBench"))
    picked = []
    for kind in ("prior_auth", "appeals_denials"):
        chosen = [rng.choice(sorted(by[kind][d])) for d in ("easy", "medium", "hard")]
        rest = sorted(p for ps in by[kind].values() for p in ps if p not in chosen)
        picked += chosen + ([] if args.no_extra else [rng.choice(rest)])
    dme = by["dme"]
    if all(dme.get(d) for d in ("easy", "medium", "hard")):  # the original draw (unchanged)
        picked += [rng.choice(sorted(dme[d])) for d in rng.sample(["easy", "medium", "hard"], 2)]
    else:  # a restricted pool (--within/--exclude): two tasks of different difficulty where possible
        diffs = rng.sample(sorted(d for d in dme if dme[d]), min(2, len([d for d in dme if dme[d]])))
        picked += [rng.choice(sorted(dme[d])) for d in diffs]
        rest = sorted(p for d in dme for p in dme[d] if p not in picked)
        picked += rng.sample(rest, max(0, min(2 - len(diffs), len(rest))))
    out = {"seed": args.seed, "benchmark": "HealthAdminBench v3", "procedure": __doc__.strip().splitlines()[2:4],
           "within": args.within, "excluded": sorted(args.exclude), "no_extra": args.no_extra,
           "tasks": [str(p) for p in picked]}
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print("\n".join(out["tasks"]))


if __name__ == "__main__":
    main()
