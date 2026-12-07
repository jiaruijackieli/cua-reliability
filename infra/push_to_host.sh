#!/usr/bin/env bash
# Run from your Mac after provision_gpu_host.sh: copies scripts and a host .env, then bootstraps.
set -euo pipefail
INFRA=$(cd "$(dirname "$0")" && pwd)
read -r IID IP < "$INFRA/.host"
SSH="ssh -i $HOME/.ssh/osworld-host.pem -o StrictHostKeyChecking=accept-new ubuntu@$IP"

# Host .env: AWS settings from the local .env, model endpoint pointed at the local vLLM
{ grep -E '^AWS_' "$INFRA/../OSWorld/.env" | sed 's/[[:space:]]*#.*$//'
  echo "OPENAI_BASE_URL=http://127.0.0.1:8000/v1"
  echo "OPENAI_API_KEY=dummy"; } > "$INFRA/.env.host"
chmod 600 "$INFRA/.env.host"

until $SSH true 2>/dev/null; do sleep 5; done
scp -i "$HOME/.ssh/osworld-host.pem" "$INFRA/host_bootstrap.sh" "$INFRA/run_eval.sh" ubuntu@"$IP":~/
$SSH "chmod +x ~/*.sh && ${MODEL_ID:+MODEL_ID=$MODEL_ID }~/host_bootstrap.sh"
scp -i "$HOME/.ssh/osworld-host.pem" "$INFRA/.env.host" ubuntu@"$IP":~/OSWorld/.env
rm "$INFRA/.env.host"
echo "Bootstrapped. Smoke test: $SSH ~/run_eval.sh"
