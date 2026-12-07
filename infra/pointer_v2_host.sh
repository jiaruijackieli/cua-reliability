#!/usr/bin/env bash
# Prepare / start the GPU host for a Pointer run on OSWorld 2.x (research/scripts/run_pointer_v2.sh).
# Config: infra/.pointer_v2_host.json {"experiment", "ip", "instance_id", "hard_stop_h"}. pointer_host.sh stays the 1.0 tool.
# Usage: infra/pointer_v2_host.sh push|assets|run
#   push    back up the host's ~/research, copy local research/ (no results) and the OSWorld-V2 checkout (code + the
#           gated task classes; no venv, caches or results) over tar+ssh, uv sync --frozen + parallel-web and anthropic 0.84.0 (as in the 1.0 venv; the lock pins 0.64, which rejects output_config) in its venv,
#           write ~/OSWorld-V2/.env.v2 (release, asset dir, judge model, placeholder website suffix)
#   assets  download the release's gated assets on the host (HF token read from stdin, never written to the host)
#   run     hard-stop timer, then run_pointer_v2.sh in tmux 'pointerv2' (log ~/pointer-v2-run.log)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CMD=$1
CONF="$ROOT/infra/.pointer_v2_host.json"
conf() { python3 -c "import json,sys; c=json.load(open(sys.argv[1])); print(c[sys.argv[2]])" "$CONF" "$1"; }
IP=$(conf ip)
EXP=$(conf experiment)
SSH=(ssh -i "$HOME/.ssh/osworld-host.pem" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new "ubuntu@$IP")
MODEL="Qwen3.8-27B Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 8"
RELEASE=osworld-v2.1
ASSETS=/home/ubuntu/OSWorld-V2/cache/osworld_v2_assets_v2.1
case $CMD in
  push)
    "${SSH[@]}" "tar czf ~/research-backup-$(date -u +%Y%m%d%H%M)-pre-$EXP.tgz --exclude=__pycache__ research"
    COPYFILE_DISABLE=1 tar --no-mac-metadata -czf - -C "$ROOT" --exclude=__pycache__ --exclude='._*' --exclude=.pytest_cache \
      --exclude=research/testing_results --exclude=research/sim_results research |
      "${SSH[@]}" "tar xzf - -C ~"
    COPYFILE_DISABLE=1 tar --no-mac-metadata -czf - -C "$ROOT" --exclude=__pycache__ --exclude='._*' --exclude=.venv \
      --exclude=OSWorld-V2/cache --exclude=OSWorld-V2/results --exclude=OSWorld-V2/logs --exclude='OSWorld-V2/*.pdf' \
      OSWorld-V2 | "${SSH[@]}" "tar xzf - -C ~"
    "${SSH[@]}" "cd ~/OSWorld-V2 && git describe --tags --exact-match && ~/.local/bin/uv sync --frozen -q &&
      ~/.local/bin/uv pip install -q parallel-web==1.3.7 anthropic==0.84.0 && .venv/bin/python -c 'import parallel, desktop_env' &&
      ls evaluation_examples/task_class/task_*.py | wc -l"
    "${SSH[@]}" "cat > ~/OSWorld-V2/.env.v2" <<EOF
OSWORLD_BENCHMARK_RELEASE=$RELEASE
OSWORLD_FILE_BASE_URL=$ASSETS
OSWORLD_EVAL_MODEL_PROVIDER=bedrock
OSWORLD_EVAL_MODEL_NAME=claude-sonnet-4-6
# The selected tasks use no mocked website; desktop_env.controllers.website refuses to import without a suffix
WEBSITE_HOST_SUFFIX=unused.invalid
EOF
    ;;
  assets)
    # stdin: the Hugging Face token (gated datasets); it only lives in this ssh session's environment
    "${SSH[@]}" "read -r HF_TOKEN; export HF_TOKEN; cd ~/OSWorld-V2 && .venv/bin/python scripts/tools/download_osworld_v2_assets.py \
      --benchmark-release $RELEASE --target-dir $ASSETS --clean 2>&1 | grep -v 'Fetching' | tail -4 &&
      find $ASSETS -type f -not -path '*/.cache/*' | wc -l && du -sh $ASSETS"
    ;;
  run)
    H=$(conf hard_stop_h)
    POLICY=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('policy', 'pointer'))" "$CONF")
    "${SSH[@]}" "sudo systemd-run --unit pointer-v2-hard-stop --on-active=${H}h /usr/sbin/shutdown -h now &&
      tmux new -d -s pointerv2 \"POLICY=$POLICY bash ~/research/scripts/run_pointer_v2.sh $EXP '$MODEL' > ~/pointer-v2-run.log 2>&1\""
    ;;
  *) echo "unknown command $CMD" >&2; exit 2 ;;
esac
