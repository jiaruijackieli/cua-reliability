"""One-line-per-policy progress of a run_closure_shard.sh run. Usage: python3 closure_status.py RESULT_DIR [MODEL]"""
import glob
import json
import statistics
import sys

out, model = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "Qwen3.8-27B")
for policy in ("none", "closurefirst", "pointer"):
    files = glob.glob(f"{out}/{policy}/{model}/*/*/status.json")
    if not files:
        continue
    st = [json.load(open(f)) for f in files]
    ev = [s for s in st if s["status"] == "evaluated"]
    mins = [s["seconds"] / 60 for s in ev if s.get("seconds")]
    print(f"{policy:13s} evaluated {len(ev):2d}/30  solved {sum(s['score'] == 1 for s in ev):2d}  "
          f"score {sum(s['score'] for s in ev):5.2f}  running {sum(s['status'] == 'running' for s in st):2d}  "
          f"infra_err {sum(s['status'] == 'infrastructure_error' for s in st)}  "
          f"median_min {statistics.median(mins) if mins else 0:.0f}")
