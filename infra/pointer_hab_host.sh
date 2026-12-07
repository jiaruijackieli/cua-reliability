#!/usr/bin/env bash
# Prepare / start the GPU host for a Pointer run on HealthAdminBench v3 (research/scripts/run_pointer_hab.sh).
# Config: infra/.pointer_hab_host.json {"experiment", "ip", "instance_id", "hard_stop_h", optional "policies" (default
# "pointer"), "benchmark_date" (0/1), "tasks_file" (host path, default ~/research/hab_pointer10.json), "observer_env"
# (observer arm: env assignments for run_pointer_hab.sh, e.g. "OBSERVER_URL=..." or "OBSERVER_GPU_UTIL=0.24")}.
# Usage: infra/pointer_hab_host.sh push|setup|run|pull
#   push   back up the host's ~/research, copy local research/ (no results) and the HealthAdminBench checkout (code
#          and tasks; no .venv, node_modules, .next, results, .env) over tar+ssh
#   setup  Node 22 LTS in ~/node (official tarball), uv sync + boto3 / parallel-web in HAB's venv, Playwright Chromium
#          and its system libraries, npm ci + build of the v3 portals
#   run    hard-stop timer, then run_pointer_hab.sh in tmux 'pointerhab' (log ~/pointer-hab-run.log)
#   pull   copy ~/hab-results/EXP to research/testing_results/EXP with step screenshots (--no-png: without) and
#          build the casefile step viewer (casefile/index.html)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CMD=$1
CONF="$ROOT/infra/.pointer_hab_host.json"
conf() { python3 -c "import json,sys; c=json.load(open(sys.argv[1])); print(c[sys.argv[2]] if len(sys.argv) < 4 else c.get(sys.argv[2], sys.argv[3]))" "$CONF" "$@"; }
IP=$(conf ip)
EXP=$(conf experiment)
KEY="$HOME/.ssh/osworld-host.pem"
SSH=(ssh -i "$KEY" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new "ubuntu@$IP")
MODEL="Qwen3.8-27B Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 8"
NODE=latest-v22.x  # Node 22 LTS (v3 portals need >= 20.9), checksum-verified
case $CMD in
  push)
    "${SSH[@]}" "tar czf ~/research-backup-$(date -u +%Y%m%d%H%M)-pre-$EXP.tgz --exclude=__pycache__ research"
    COPYFILE_DISABLE=1 tar --no-mac-metadata -czf - -C "$ROOT" --exclude=__pycache__ --exclude='._*' --exclude=.pytest_cache \
      --exclude=research/testing_results --exclude=research/sim_results research |
      "${SSH[@]}" "tar xzf - -C ~"
    COPYFILE_DISABLE=1 tar --no-mac-metadata -czf - -C "$ROOT" --exclude=__pycache__ --exclude='._*' --exclude=.venv \
      --exclude=node_modules --exclude=.next --exclude=HealthAdminBench/results --exclude=HealthAdminBench/.env \
      HealthAdminBench | "${SSH[@]}" "tar xzf - -C ~"
    ;;
  setup)
    "${SSH[@]}" "set -e; export PATH=\$HOME/node/bin:\$HOME/.local/bin:\$PATH
      if ! node --version 2>/dev/null | grep -q '^v22'; then
        mkdir -p ~/node-dl && cd ~/node-dl && curl -fsSL https://nodejs.org/dist/$NODE/SHASUMS256.txt | grep 'linux-x64.tar.xz\$' > sum.txt &&
        f=\$(awk '{print \$2}' sum.txt) && curl -fsSLO https://nodejs.org/dist/$NODE/\$f && sha256sum -c sum.txt &&
        rm -rf ~/node && mkdir ~/node && tar xJf \$f -C ~/node --strip-components=1
      fi
      node --version
      cd ~/HealthAdminBench && uv sync -q && uv pip install -q boto3 parallel-web==1.3.7 psutil &&
      .venv/bin/python -m playwright install chromium > /dev/null && sudo .venv/bin/python -m playwright install-deps chromium > /dev/null &&
      cp -n .env.example .env && .venv/bin/python -c 'import boto3, parallel, psutil, harness; print(\"hab venv ok\")'
      cd benchmark/v3/portals && npm ci --no-audit --no-fund > /dev/null && npm run build > ~/hab-portals-build.log 2>&1 && tail -2 ~/hab-portals-build.log"
    ;;
  run)
    H=$(conf hard_stop_h)
    POL=$(conf policies pointer)
    BD=$(conf benchmark_date 0)
    TF=$(conf tasks_file '$HOME/research/hab_pointer10.json')
    OBS_ENV=$(conf observer_env '')  # observer arm, e.g. "OBSERVER_URL=http://127.0.0.1:8001/v1" (run_pointer_hab.sh)
    "${SSH[@]}" "sudo systemctl reset-failed pointer-hab-hard-stop.timer pointer-hab-hard-stop.service 2>/dev/null; sudo systemd-run --unit pointer-hab-hard-stop --on-active=${H}h /usr/sbin/shutdown -h now &&
      tmux new -d -s pointerhab \"POLICIES='$POL' BENCHMARK_DATE=$BD TASKS_FILE=$TF $OBS_ENV bash ~/research/scripts/run_pointer_hab.sh $EXP '$MODEL' > ~/pointer-hab-run-$EXP.log 2>&1\""
    ;;
  pull)
    mkdir -p "$ROOT/research/testing_results/$EXP"
    # step screenshots are pulled by default (the step viewer needs them); --no-png skips them and HAB's traces
    EXCL=(--exclude=traces)
    [ "${2:-}" = --no-png ] && EXCL=(--exclude='*.png' --exclude=traces)
    rsync -az "${EXCL[@]}" -e "ssh -i $KEY -o BatchMode=yes" "ubuntu@$IP:hab-results/$EXP/" "$ROOT/research/testing_results/$EXP/"
    if [ -d "$ROOT/research/testing_results/$EXP/casefile" ]; then
      python3 "$ROOT/research/scripts/casefile_viewer.py" "$ROOT/research/testing_results/$EXP" || true
    fi
    ;;
  *) echo "unknown command $CMD" >&2; exit 2 ;;
esac
