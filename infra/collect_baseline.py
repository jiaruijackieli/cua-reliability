"""Continuously copy baseline artifacts to this workspace while the AWS job runs."""
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
HOST = json.loads((ROOT / "infra/.baseline_host.json").read_text())
# Optional argument: a later experiment directory, e.g. baseline-multi30-20261024-parserfix.
EXP = sys.argv[1] if len(sys.argv) > 1 else "baseline-multi30-20261022"
OUT = ROOT / "research/testing_results" / EXP
OUT.mkdir(parents=True, exist_ok=True)
for marker in ("finished-at.txt", "suite-exit-code.txt"):
    (OUT / marker).unlink(missing_ok=True)
KEY = Path.home() / ".ssh/osworld-host.pem"
TARGET = "ubuntu@" + HOST["ip"]
SSH = ["ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", TARGET]

for _ in range(500):
    try:
        # Refresh the report even while the experiment is still in progress.
        if EXP == "baseline-multi30-20261022":
            subprocess.run(SSH + ["cd ~/OSWorld; .venv/bin/python ~/research/scripts/baseline_report.py ~/OSWorld/results/" + EXP],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        copied = subprocess.run(["rsync", "-az", "--timeout=30", "-e",
            f"ssh -i {KEY} -o BatchMode=yes -o ConnectTimeout=10",
            "--exclude", "*.png", "--exclude", "*.mp4", "--exclude", "*.tmp",
            TARGET + ":OSWorld/results/" + EXP + "/", str(OUT) + "/"], timeout=90)
        log = "~/parserfix-run.log" if EXP.endswith("parserfix") else "~/baseline-run.log"
        boot = subprocess.run(SSH + [f"if [ -f {log} ]; then tail -100 {log}; else tail -100 ~/baseline-bootstrap.log; fi"],
                              capture_output=True, text=True, timeout=30)
        if boot.returncode == 0:
            (OUT / "bootstrap-tail.log").write_text(boot.stdout)
        if copied.returncode == 0 and (OUT / "finished-at.txt").exists():
            pending = subprocess.run(SSH + [f"test -f ~/OSWorld/results/{EXP}/pending-infrastructure-retries"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            if pending.returncode == 1:
                print("Final baseline report collected:", OUT / "report.md", flush=True)
                sys.exit(0)
    except (subprocess.TimeoutExpired, OSError) as exc:
        print(type(exc).__name__, str(exc), flush=True)
    time.sleep(60)
print("Collector deadline reached; inspect the AWS host if final artifacts are missing", flush=True)
