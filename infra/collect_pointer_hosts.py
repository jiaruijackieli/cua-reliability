"""Copy a pointer run split over several GPU hosts into research/testing_results/EXP.

Usage: python3 infra/collect_pointer_hosts.py   (hosts from infra/.pointer_hosts.json)
Each host runs run_closure_shard.sh as EXP-<host> (own desktop tag, so one host's cleanup can't touch another's
VMs) on its slice of the tasks. Every minute: rsync each host into EXP/host-<X>/ (no screenshots/videos), link
all task dirs into EXP/<policy>/Qwen3.8-27B (config "policy", default pointer), and write report.local.md with pointer_report.py against the
comparison arms in the config. GPU $ is summed over the hosts (pointer_report's own figure assumes one host).
Exits once every host has written finished-at.txt.
"""
import datetime as dt
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONF = json.loads((ROOT / "infra/.pointer_hosts.json").read_text())
EXP, MODEL = CONF["experiment"], CONF["model"]
ARM = CONF.get("policy", "pointer")  # results dir of the arm the hosts run (pointer or closurefirst)
OUT = ROOT / "research/testing_results" / EXP
OUT.mkdir(parents=True, exist_ok=True)
KEY = Path.home() / ".ssh/osworld-host.pem"
SSH = f"ssh -i {KEY} -o BatchMode=yes -o ConnectTimeout=10"
HOST_DOLLARS_PER_HOUR = 3.36  # g7e.2xlarge on-demand, us-east-1


def merge():
    arm = OUT / ARM / MODEL
    for host in CONF["hosts"]:
        for task in (OUT / f"host-{host}" / ARM / MODEL).glob("*/*"):
            if not task.is_dir():
                continue
            link = arm / task.parent.name / task.name
            if not link.exists():
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(task.resolve())


def gpu_line():
    hours, evaluated = 0.0, 0
    for host in CONF["hosts"]:
        d = OUT / f"host-{host}"
        try:
            start = dt.datetime.fromisoformat((d / "started-at.txt").read_text().strip().replace("Z", "+00:00"))
        except (OSError, ValueError):
            continue
        fin = d / "finished-at.txt"
        end = (dt.datetime.fromisoformat(fin.read_text().strip().replace("Z", "+00:00")) if fin.exists()
               else dt.datetime.now(dt.timezone.utc))
        hours += (end - start).total_seconds() / 3600
        evaluated += len(list((d / ARM / MODEL).glob("*/*/result.txt")))
    if not evaluated:
        return ""
    return (f"\nGPU (all hosts): {hours:.2f} host-h x ${HOST_DOLLARS_PER_HOUR}/h = ${hours * HOST_DOLLARS_PER_HOUR:.2f}, "
            f"${hours * HOST_DOLLARS_PER_HOUR / evaluated:.2f} per evaluated task ({evaluated}); excludes model-load "
            "time before started-at. The arm row's gpu_usd above is blank because the hosts ran in parallel.\n")


for _ in range(720):
    for host, h in CONF["hosts"].items():
        dest = OUT / f"host-{host}"
        dest.mkdir(exist_ok=True)
        try:
            subprocess.run(["rsync", "-az", "--timeout=30", "-e", SSH,
                            "--exclude", "*.png", "--exclude", "*.mp4", "--exclude", "*.tmp",
                            f"ubuntu@{h['ip']}:OSWorld/results/{EXP}-{host}/", f"{dest}/"], timeout=180)
            tail = subprocess.run(SSH.split() + [f"ubuntu@{h['ip']}", "tail -40 ~/pointer-run.log"],
                                  capture_output=True, text=True, timeout=30)
            if tail.returncode == 0:
                (dest / "run-tail.log").write_text(tail.stdout)
        except (subprocess.TimeoutExpired, OSError) as exc:
            print(host, type(exc).__name__, exc, flush=True)
    merge()
    if (OUT / ARM / MODEL).exists():
        compare = [str(ROOT / c) for c in CONF.get("compare", [])]
        with open(OUT / "report.local.md", "w") as f:
            subprocess.run(["python3", str(ROOT / "research/scripts/pointer_report.py"),
                            str(OUT / ARM / MODEL), *compare], stdout=f, stderr=subprocess.STDOUT)
            f.write(gpu_line())
    if all((OUT / f"host-{host}" / "finished-at.txt").exists() for host in CONF["hosts"]):
        print("All hosts finished:", OUT, flush=True)
        break
    time.sleep(60)
