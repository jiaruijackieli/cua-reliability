#!/usr/bin/env bash
# Bring the remaining hosts of a pointer run up from host A's AMI and join them to the shared queue.
# Usage: infra/bringup_pointer_hosts.sh AMI MINUTES HOST...   (e.g. ami-XXXXXXXX 240 B C D)
# Waits for the AMI to be available, then launch_g7e_retry.sh until every HOST has launched or MINUTES pass.
# Each launched host is added to infra/.pointer_hosts.json and prepared in the background: push, freeze (must
# match A's package lists, else it is left idle and reported), prewarm, run. The collector is restarted after each
# join so it picks up the new host (it reads the config once).
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
AWS=~/.local/bin/aws
AMI=$1 MINUTES=$2; shift 2
LEFT=("$@")
CONF=infra/.pointer_hosts.json
LOG=infra/.bringup.log
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$LOG"; }

until [ "$($AWS ec2 describe-images --region us-east-1 --image-ids "$AMI" --query 'Images[0].State' --output text)" = available ]; do
  sleep 120
done
log "AMI $AMI available"

prepare() {
  local H=$1
  for i in $(seq 60); do infra/pointer_host.sh freeze "$H" > /dev/null 2>&1 && break; sleep 10; done
  infra/pointer_host.sh push "$H" >> "$LOG" 2>&1 || { log "$H push FAILED"; return; }
  infra/pointer_host.sh freeze "$H" >> "$LOG" 2>&1
  for v in osworld serving; do
    if ! diff -q "infra/.freeze-A-$v.txt" "infra/.freeze-$H-$v.txt" > /dev/null; then
      log "$H $v packages differ from A -- NOT starting"; return
    fi
  done
  infra/pointer_host.sh prewarm "$H" >> "$LOG" 2>&1
  infra/pointer_host.sh run "$H" >> "$LOG" 2>&1 && log "$H running" || log "$H run FAILED"
}

restart_collector() {
  [ -f infra/.pointer_collector.pid ] && kill "$(cat infra/.pointer_collector.pid)" 2> /dev/null
  nohup python3 infra/collect_pointer_hosts.py >> infra/.pointer_collector.log 2>&1 &
  echo $! > infra/.pointer_collector.pid
}

end=$(( $(date +%s) + 60 * MINUTES ))
while [ ${#LEFT[@]} -gt 0 ] && [ "$(date +%s)" -lt "$end" ]; do
  out=$(infra/launch_g7e_retry.sh "$AMI" $(( (end - $(date +%s)) / 60 + 1 )) "${LEFT[@]}" | tee -a "$LOG" | grep '^LAUNCHED')
  [ -n "$out" ] || break
  read -r _ H ID AZ <<< "$out"
  $AWS ec2 wait instance-running --region us-east-1 --instance-ids "$ID"
  read -r IP PIP <<< "$($AWS ec2 describe-instances --region us-east-1 --instance-ids "$ID" \
    --query 'Reservations[0].Instances[0].[PublicIpAddress,PrivateIpAddress]' --output text)"
  python3 - "$CONF" "$H" "$ID" "$IP" "$PIP" "$AMI" <<'EOF'
import json, sys
p, h, i, ip, pip, ami = sys.argv[1:]
c = json.load(open(p))
c["hosts"][h] = {"instance_id": i, "ip": ip, "private_ip": pip, "ami": ami}
open(p, "w").write(json.dumps(c, indent=1) + "\n")
EOF
  log "$H launched $ID $AZ $IP"
  LEFT=("${LEFT[@]/$H}"); LEFT=($(printf '%s\n' "${LEFT[@]}" | grep .))
  restart_collector
  prepare "$H" &
done
[ ${#LEFT[@]} -gt 0 ] && log "never launched: ${LEFT[*]}"
wait
log "bring-up done"
