"""Copy every shard of a multi-host baseline run into one local directory.

Hosts and shards come from infra/.baseline_hosts.json. Each host serves one model,
so task directories never collide; shard-level files carry the shard name.
Exits once every shard has written finished-at-<shard>.txt, after a final report.
"""
import json
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
CONF = json.loads((ROOT / "infra/.baseline_hosts.json").read_text())
EXP = CONF["experiment"]
OUT = ROOT / "research/testing_results" / EXP
OUT.mkdir(parents=True, exist_ok=True)
KEY = Path.home() / ".ssh/osworld-host.pem"
SSH = f"ssh -i {KEY} -o BatchMode=yes -o ConnectTimeout=10"

for _ in range(400):
    for shard, host in CONF["shards"].items():
        try:
            subprocess.run(["rsync", "-az", "--timeout=30", "-e", SSH,
                            "--exclude", "*.png", "--exclude", "*.mp4", "--exclude", "*.tmp",
                            f"ubuntu@{host['ip']}:OSWorld/results/{EXP}/", f"{OUT}/"], timeout=120)
            tail = subprocess.run(SSH.split() + [f"ubuntu@{host['ip']}", "tail -40 ~/fixed-run.log"],
                                  capture_output=True, text=True, timeout=30)
            if tail.returncode == 0:
                (OUT / f"run-tail-{shard}.log").write_text(tail.stdout)
        except (subprocess.TimeoutExpired, OSError) as exc:
            print(shard, type(exc).__name__, exc, flush=True)
    if (OUT / "tasks.json").exists():
        subprocess.run(["python3", str(ROOT / "research/scripts/baseline_report.py"), str(OUT)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if all((OUT / f"finished-at-{s}.txt").exists() for s in CONF["shards"]):
        print("All shards finished:", OUT / "report.md", flush=True)
        break
    time.sleep(60)
