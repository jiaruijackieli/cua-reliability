#!/usr/bin/env bash
# Run from your Mac after provision_cpu_host.sh. Syncs the *local* OSWorld checkout (with the
# Bedrock patches to the Claude agent) and research/ (the Constraint Closure agent) to the host, installs deps, and writes a host .env.
# Safe to re-run after local code changes.
set -euo pipefail
INFRA=$(cd "$(dirname "$0")" && pwd)
read -r IID IP < "$INFRA/.host"
KEY=$HOME/.ssh/osworld-host.pem
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new ubuntu@$IP"

until $SSH true 2>/dev/null; do sleep 5; done
rsync -az --delete -e "ssh -i $KEY" \
  --exclude .venv --exclude .git --exclude results --exclude logs --exclude .env \
  --exclude __pycache__ --exclude cache --exclude run-*.log \
  "$INFRA/../OSWorld/" ubuntu@"$IP":~/OSWorld/
rsync -az --delete -e "ssh -i $KEY" \
  --exclude results --exclude __pycache__ \
  "$INFRA/../research/" ubuntu@"$IP":~/research/
scp -i "$KEY" "$INFRA/run_eval_claude.sh" ubuntu@"$IP":~/

# Host .env: only the AWS settings (VM provider + Bedrock auth); no third-party API keys
{ grep -E '^AWS_' "$INFRA/../OSWorld/.env" | sed 's/[[:space:]]*#.*$//'
  echo "AWS_DEFAULT_REGION=$(grep -E '^AWS_REGION=' "$INFRA/../OSWorld/.env" | sed 's/[[:space:]]*#.*$//; s/^AWS_REGION=//')"
} | $SSH "umask 077; cat > ~/OSWorld/.env"

$SSH 'set -e; chmod +x ~/run_eval_claude.sh
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH=$HOME/.local/bin:$PATH
  command -v tmux >/dev/null || (sudo apt-get update -qq && sudo apt-get install -y -qq tmux)
  cd ~/OSWorld && mkdir -p logs && uv sync'
echo "Ready. Smoke test: $SSH ~/run_eval_claude.sh"
