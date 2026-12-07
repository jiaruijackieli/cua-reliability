#!/usr/bin/env bash
# Runs ON the observer GPU host of the HAB observer arm: serves the GUI observer model on 127.0.0.1:8001 (reached from
# the run host over an ssh tunnel; run_pointer_hab.sh OBSERVER_HOST=...). Same vLLM env and model revision as the
# 10-25 baseline. The run host stops this host when its run ends; HARD_STOP_H is the fallback.
# Usage: serve_observer.sh EXP [UTIL]   (in tmux; log ~/hab-observer/EXP/serve.log)
set -euo pipefail
EXP=$1 UTIL=${2:-0.90}
NAME=UI-Mate-9B REPO=tencent/UI-Mate-9B REVISION=05dd5f2975195a5bb03d4363e8767f12158c8421
OUT="$HOME/hab-observer/$EXP"; mkdir -p "$OUT"
sudo systemctl reset-failed observer-hard-stop.timer observer-hard-stop.service 2>/dev/null || true
sudo systemd-run --unit observer-hard-stop --on-active=${HARD_STOP_H:-8}h /usr/sbin/shutdown -h now
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu.txt"
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions.txt" || true
printf '%s\n' "observer=$NAME repo=$REPO revision=$REVISION util=$UTIL max_len=32768 max_seqs=16 eager" > "$OUT/run.txt"
date -u +%FT%TZ > "$OUT/started-at.txt"
exec "$HOME/baseline-serving/bin/vllm" serve "$REPO" --revision "$REVISION" \
  --served-model-name "$NAME" --host 127.0.0.1 --port 8001 \
  --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization "$UTIL" \
  --max-model-len 32768 --max-num-seqs 16 --max-num-batched-tokens 16384 \
  --limit-mm-per-prompt '{"image":2,"video":0}' \
  --mm-encoder-tp-mode data --chat-template-content-format openai --enforce-eager > "$OUT/serve.log" 2>&1
