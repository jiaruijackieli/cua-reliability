#!/usr/bin/env bash
# Runs ON the CPU runner, next to (not inside) an experiment. Waits for the experiment's tmux session
# to end, for any reason (finished, quota stop, crash), then:
#   1. terminates leftover OSWorld client VMs (instances launched from the OSWorld AMI, never this runner)
#   2. stops this runner (stop, not terminate: results live only on its disk; terminate it after pulling them)
# It never touches the experiment itself.
#   ./auto_shutdown.sh                          # watch tmux session 'pilot'
#   SESSION=eval GRACE=300 ./auto_shutdown.sh   # other session / longer wait for OSWorld's own cleanup
#   DRY_RUN=1 ./auto_shutdown.sh                # report what would happen, change nothing
# Start it detached:  tmux new-session -d -s watchdog ~/auto_shutdown.sh
set -euo pipefail
SESSION=${SESSION:-pilot}
GRACE=${GRACE:-120}                       # seconds to let OSWorld close its own VMs first
POLL=${POLL:-60}
CLIENT_AMI=${CLIENT_AMI:-ami-0d23263edb96951d8}   # IMAGE_ID_MAP us-east-1 in desktop_env/providers/aws/manager.py
DRY_RUN=${DRY_RUN:-0}
PY=$HOME/OSWorld/.venv/bin/python
LOG=$HOME/auto_shutdown.log
cd ~/OSWorld
set -a; source .env; set +a
log() { echo "[$(date -u +%FT%TZ)] $*" | tee -a "$LOG"; }

TOKEN=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 300')
SELF=$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-id)
[[ $SELF == i-* ]] || { log "Could not read this runner's instance id from IMDS; aborting."; exit 1; }

tmux has-session -t "$SESSION" 2>/dev/null || { log "No tmux session '$SESSION' to watch; aborting."; exit 1; }
log "Watching tmux session '$SESSION' on $SELF (client AMI $CLIENT_AMI, dry_run=$DRY_RUN)"
while tmux has-session -t "$SESSION" 2>/dev/null; do sleep "$POLL"; done
log "Session '$SESSION' ended; waiting ${GRACE}s for OSWorld's own cleanup"
sleep "$GRACE"

SELF=$SELF CLIENT_AMI=$CLIENT_AMI DRY_RUN=$DRY_RUN "$PY" - <<'EOF' 2>&1 | tee -a "$LOG"
import os, boto3
ec2 = boto3.client("ec2", region_name=os.environ["AWS_REGION"])
self_id, dry = os.environ["SELF"], os.environ["DRY_RUN"] == "1"
pages = ec2.get_paginator("describe_instances").paginate(Filters=[
    {"Name": "image-id", "Values": [os.environ["CLIENT_AMI"]]},
    {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}])
ids = [i["InstanceId"] for p in pages for r in p["Reservations"] for i in r["Instances"]
       if i["InstanceId"] != self_id]
print(f"Leftover client VMs: {ids or 'none'}")
if ids and not dry:
    try:
        ec2.terminate_instances(InstanceIds=ids)
        print(f"Terminated {len(ids)} client VM(s)")
    except Exception as e:  # still stop the runner below
        print(f"FAILED to terminate client VMs {ids}: {e}")
if dry:
    print(f"DRY_RUN: would stop runner {self_id}")
else:
    ec2.stop_instances(InstanceIds=[self_id])
    print(f"Stopping runner {self_id}")
EOF
