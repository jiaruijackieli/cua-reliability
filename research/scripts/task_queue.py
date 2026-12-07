"""Shared task queue for one run split over several GPU hosts (user, 2026-10-26: "the first available host takes
the next task"). The queue is a JSON file on one host; a claim is atomic under flock. Other hosts claim over ssh
(the security group allows only port 22 inside the VPC, and the IAM user has no SQS/DynamoDB/S3).

    python3 task_queue.py init DIR domain/task ...   # order = claim order (longest first)
    python3 task_queue.py claim DIR HOST             # prints domain/task, or nothing once the queue is empty
    python3 task_queue.py status DIR

A worker claims only when one of its desktops is free, so no host holds more tasks than it can run. A claimed task
stays with its host (infrastructure retries happen there), so nothing needs the queue host after the last claim.
Only the standard library: claims run under the system python3 on the queue host.
"""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

SSH_KEY = Path.home() / ".ssh/osworld-host.pem"


def _locked(qdir, update):
    qdir = Path(qdir)
    with open(qdir / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads((qdir / "queue.json").read_text())
        out = update(state)
        tmp = qdir / "queue.json.tmp"
        tmp.write_text(json.dumps(state, indent=1))
        os.replace(tmp, qdir / "queue.json")
        return out


def init(qdir, tasks):
    qdir = Path(qdir)
    qdir.mkdir(parents=True, exist_ok=True)
    assert not (qdir / "queue.json").exists(), f"{qdir}/queue.json exists; a queue is initialised once"
    assert len(set(tasks)) == len(tasks) and all(t.count("/") == 1 for t in tasks), tasks
    (qdir / "queue.json").write_text(json.dumps({"pending": list(tasks), "claimed": []}, indent=1))


def claim(qdir, host):
    def take(state):
        if not state["pending"]:
            return None
        task = state["pending"].pop(0)
        state["claimed"].append({"task": task, "host": host, "at": dt.datetime.now(dt.timezone.utc).isoformat()})
        return task
    return _locked(qdir, take)


class Client:
    """Claims from a local queue dir, or from QUEUE = user@ip:dir over ssh."""

    def __init__(self, spec, host, retries=5):
        self.spec, self.host, self.retries = spec, host, retries

    def claim(self):
        if ":" not in self.spec:
            task = claim(self.spec, self.host)
        else:
            remote, qdir = self.spec.split(":", 1)
            cmd = ["ssh", "-i", str(SSH_KEY), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                   "-o", "StrictHostKeyChecking=accept-new", remote,
                   f"python3 ~/research/scripts/task_queue.py claim {qdir} {self.host}"]
            for attempt in range(self.retries):
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if r.returncode == 0:
                    break
                print(f"queue claim failed ({r.returncode}): {r.stderr.strip()[-300:]}", flush=True)
                time.sleep(10 * (attempt + 1))
            else:
                raise RuntimeError(f"queue {self.spec} unreachable after {self.retries} tries")
            task = r.stdout.strip() or None
        return tuple(task.split("/")) if task else None


def main():
    cmd, qdir = sys.argv[1], sys.argv[2]
    if cmd == "init":
        init(qdir, sys.argv[3:])
    elif cmd == "claim":
        print(claim(qdir, sys.argv[3]) or "")
    elif cmd == "status":
        state = json.loads((Path(qdir) / "queue.json").read_text())
        per_host = {}
        for c in state["claimed"]:
            per_host[c["host"]] = per_host.get(c["host"], 0) + 1
        print(f"pending {len(state['pending'])}, claimed {len(state['claimed'])}: {per_host}")
    else:
        sys.exit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
