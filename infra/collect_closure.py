"""Copy a run_closure_shard.sh run from its GPU host into research/testing_results/EXP.

Usage: python3 infra/collect_closure.py EXP IP
Pulls every minute (no screenshots/videos), saves the tail of ~/closure-run.log, regenerates
report.md with closure_report.py, and exits once the host has written finished-at.txt.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXP, IP = sys.argv[1], sys.argv[2]
OUT = ROOT / "research/testing_results" / EXP
OUT.mkdir(parents=True, exist_ok=True)
KEY = Path.home() / ".ssh/osworld-host.pem"
SSH = f"ssh -i {KEY} -o BatchMode=yes -o ConnectTimeout=10"

for _ in range(720):
    try:
        subprocess.run(["rsync", "-az", "--timeout=30", "-e", SSH,
                        "--exclude", "*.png", "--exclude", "*.mp4", "--exclude", "*.tmp",
                        f"ubuntu@{IP}:OSWorld/results/{EXP}/", f"{OUT}/"], timeout=180)
        tail = subprocess.run(SSH.split() + [f"ubuntu@{IP}", "tail -40 ~/closure-run.log"],
                              capture_output=True, text=True, timeout=30)
        if tail.returncode == 0:
            (OUT / "run-tail.log").write_text(tail.stdout)
    except (subprocess.TimeoutExpired, OSError) as exc:
        print(type(exc).__name__, exc, flush=True)
    dirs = [str(d) for d in sorted(OUT.glob("*/Qwen3.8-27B")) if d.parent.name != "smoke"]
    if dirs:
        with open(OUT / "report.local.md", "w") as f:
            subprocess.run(["python3", str(ROOT / "research/scripts/closure_report.py"), *dirs],
                           stdout=f, stderr=subprocess.STDOUT)
    if (OUT / "finished-at.txt").exists():
        print("Run finished:", OUT, flush=True)
        break
    time.sleep(60)
