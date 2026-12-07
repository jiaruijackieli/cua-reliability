#!/usr/bin/env bash
# Local end-of-run guard for an OSWorld 2.x run on host A (infra/.pointer_v2_host.json). Waits until the run has
# finished (collector synced finished-at.txt) or the host is no longer running (self-stop / hard stop), or 16.5 h
# passed; then, after a grace period for the host's own cleanup: stops host A if still running, terminates desktops
# tagged Experiment=EXP, kills the collector. Log: infra/.v2_run_guard.log
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
conf() { python3 -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$ROOT/infra/.pointer_v2_host.json" "$1"; }
EXP=$(conf experiment); HOST=$(conf instance_id); R=us-east-1
OUT="$ROOT/research/testing_results/$EXP"
log() { echo "$(date -u +%FT%TZ) $*"; }
state() { aws ec2 describe-instances --region $R --instance-ids "$HOST" --query 'Reservations[0].Instances[0].State.Name' --output text 2>/dev/null; }
deadline=$(( $(date +%s) + 59400 ))
log "guarding $EXP host $HOST"
while :; do
  s=$(state)
  if [ -f "$OUT/finished-at.txt" ]; then log "run finished ($(cat "$OUT/finished-at.txt")), host $s"; sleep 900; break; fi
  if [ "$s" = stopped ] || [ "$s" = stopping ]; then log "host $s before finished-at.txt synced"; sleep 60; break; fi
  if [ "$(date +%s)" -gt "$deadline" ]; then log "deadline reached"; break; fi
  sleep 300
done
s=$(state)
if [ "$s" = running ] || [ "$s" = pending ]; then log "host still $s -> stopping"; aws ec2 stop-instances --region $R --instance-ids "$HOST" >/dev/null; fi
ids=$(aws ec2 describe-instances --region $R --filters "Name=tag:Experiment,Values=$EXP" \
  Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text)
if [ -n "$ids" ]; then log "terminating desktops: $ids"; aws ec2 terminate-instances --region $R --instance-ids $ids >/dev/null; fi
pid=$(cat "$ROOT/infra/.pointer_v2_collector.pid" 2>/dev/null)
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then log "killing collector $pid"; kill "$pid"; fi
aws ec2 wait instance-stopped --region $R --instance-ids "$HOST" 2>/dev/null
log "final: host $(state); running instances in $R: $(aws ec2 describe-instances --region $R --filters Name=instance-state-name,Values=pending,running --query 'Reservations[].Instances[].InstanceId' --output text)"
