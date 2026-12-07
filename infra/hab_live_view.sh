#!/usr/bin/env bash
# Watch a running HealthAdminBench run from this Mac: copies research/scripts/hab_live_view.py to the host
# (~/hab_live_view.py, outside ~/research so the experiment's code is untouched), (re)starts it in tmux 'habview'
# bound to the host's 127.0.0.1, opens an SSH tunnel and the browser. Read-only: it only reads ~/hab-results.
# Ctrl-C closes the tunnel; the viewer keeps running on the host (stop: infra/hab_live_view.sh stop).
# Usage: infra/hab_live_view.sh [EXP]          default EXP: "experiment" in infra/.pointer_hab_host.json
#        infra/hab_live_view.sh --latest       newest run directory on the host
#        infra/hab_live_view.sh stop
#   env: HAB_IP (default "ip" in the config), PORT (local and remote, default 8765)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CONF="$ROOT/infra/.pointer_hab_host.json"
conf() { python3 -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$CONF" "$1"; }
IP=${HAB_IP:-$(conf ip)}
PORT=${PORT:-8765}
KEY="$HOME/.ssh/osworld-host.pem"
SSHOPT=(-i "$KEY" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new)
SSH=(ssh "${SSHOPT[@]}" "ubuntu@$IP")
if [ "${1:-}" = stop ]; then
  "${SSH[@]}" "tmux kill-session -t habview 2>/dev/null; echo viewer stopped"; exit 0
fi
case "${1:-}" in
  --latest) EXPARG="" ;;
  "") EXPARG="--exp $(conf experiment)" ;;
  *) EXPARG="--exp $1" ;;
esac
scp -q "${SSHOPT[@]}" "$ROOT/research/scripts/hab_live_view.py" "ubuntu@$IP:hab_live_view.py"
"${SSH[@]}" "tmux kill-session -t habview 2>/dev/null; tmux new -d -s habview 'python3 ~/hab_live_view.py $EXPARG --port $PORT 2>&1 | tee ~/hab_live_view.log'; sleep 1; cat ~/hab_live_view.log"
echo "tunnel: http://localhost:$PORT  (Ctrl-C to close)"
( sleep 2; open "http://localhost:$PORT" ) &
exec ssh "${SSHOPT[@]}" -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L "$PORT:127.0.0.1:$PORT" "ubuntu@$IP"
