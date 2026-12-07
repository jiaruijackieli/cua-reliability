"""Copy a Pointer OSWorld 2.x run (run_pointer_v2.sh) from its GPU host into research/testing_results/EXP.

Usage: python3 infra/collect_pointer_v2.py   (host from infra/.pointer_v2_host.json)
Every 2 min: rsync ~/OSWorld-V2/results/EXP/ (no screenshots/videos) and write report.local.md with
pointer_v2_report.py. Exits once the host has written finished-at.txt.
"""
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONF = json.loads((ROOT / "infra/.pointer_v2_host.json").read_text())
EXP, IP = CONF["experiment"], CONF["ip"]
OUT = ROOT / "research/testing_results" / EXP
OUT.mkdir(parents=True, exist_ok=True)
KEY = Path.home() / ".ssh/osworld-host.pem"

while True:
    try:
        subprocess.run(["rsync", "-a", "-e", f"ssh -i {KEY} -o BatchMode=yes -o ConnectTimeout=10",
                        "--exclude=*.png", "--exclude=*.mp4", f"ubuntu@{IP}:OSWorld-V2/results/{EXP}/", f"{OUT}/"],
                       timeout=300)
    except subprocess.TimeoutExpired:
        pass
    arm = OUT / CONF.get("policy", "pointer") / "Qwen3.8-27B"
    if arm.exists():
        with open(OUT / "report.local.md", "w") as f:
            subprocess.run(["python3", str(ROOT / "research/scripts/pointer_v2_report.py"), str(arm)], stdout=f,
                           stderr=subprocess.STDOUT)
    if (OUT / "finished-at.txt").exists():
        break
    time.sleep(120)
