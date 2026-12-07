#!/usr/bin/env bash
# One host's share of the 2026-10-25 full rerun (all fixes in osworld_baseline.py).
# Usage: run_baseline_shard.sh SHARD "NAME REPO REVISION [VMS]" ["NAME REPO REVISION [VMS]" ...]
# Stages run in order, one served model at a time on the host's single GPU.
# Tasks come from ~/research/task_order.json (longest first) unless TASKS_<SHARD>
# names a subset. Each shard tags its desktops separately, so one host's cleanup
# never touches another host's VMs.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
export OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
cd "$HOME/OSWorld"
set -a; source .env; set +a
# Desktops per GPU are fixed per model (vms_per_gpu.sh); check every stage before anything starts
source "$HOME/research/scripts/vms_per_gpu.sh"
for stage in "${@:2}"; do
  read -r name _ _ envs <<< "$stage"
  fixed=$(vms_per_gpu "$name") || exit 2
  if [ -n "$envs" ] && [ "$envs" != "$fixed" ]; then
    echo "Desktops per GPU are fixed at $fixed for $name (got $envs)" >&2; exit 2
  fi
done
export PYTHONPATH=.:"$HOME/research/vendor"
# Desktop TTL must outlast the task wall-time limit plus setup.
export DEFAULT_TTL_MINUTES=150
EXP=baseline-multi30-20261025-fixed
SHARD=$1; shift
export BASELINE_EXPERIMENT="$EXP-$SHARD"
OUT="$HOME/OSWorld/results/$EXP"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
PY="$HOME/OSWorld/.venv/bin/python"
SERVE="$HOME/baseline-serving/bin/vllm"
cp evaluation_examples/pilot_multi30.json "$OUT/tasks.json"
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions-$SHARD.txt" || cp "$HOME/baseline-serving-versions.txt" "$OUT/serving-versions-$SHARD.txt"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu-$SHARD.txt"
"$PY" - "$OUT" "$SHARD" "$@" <<'PY'
import hashlib, json, sys
from pathlib import Path
home = Path.home()
m = json.loads((home / "research/baseline_manifest.json").read_text())
m["date"] = "2026-10-25"
m["experiment"] = "baseline-multi30-20261025-fixed: full rerun of all 3 models x 30 tasks"
m["changes_since_20261022"] = [
    "normalize_response: repair missing <action> block / opening <tool_call> tag (2026-10-24)",
    "normalize_response: repair <action> fused with the tool call (Qwen3.5-9B)",
    "normalize_response: alias Qwen-native actions key/key_press->hotkey, left_click_drag->drag, "
    "hscroll->scroll(horizontal), terminate->finished, screenshot->wait",
    "enable_proxy=False (proxy pool had placeholder credentials; matches the Haiku pilot)",
    "task wall-time limit 40 -> 90 min, desktop TTL 60 -> 150 min",
    "serving: one model per GPU, max-num-seqs = envs, CUDA graphs unless startup fails (then eager)",
]
m["shard"] = sys.argv[2]
m["stages"] = sys.argv[3:]
files = ["OSWorld/evaluation_examples/pilot_multi30.json", "research/vendor/agents/ui_mate_agent.py",
         "research/vendor/agents/demo_workflow.py", "research/scripts/osworld_baseline.py",
         "research/scripts/run_baseline_shard.sh", "research/task_order.json"]
m["sha256"] = {k: hashlib.sha256((home / k).read_bytes()).hexdigest() for k in files}
(Path(sys.argv[1]) / f"manifest-{sys.argv[2]}.json").write_text(json.dumps(m, indent=2) + "\n")
PY
pids=()
evalpid=""
stop_trees() {
  "$PY" - "$@" <<'PY'
import sys, psutil
processes = {}
for pid in sys.argv[1:]:
    try:
        parent = psutil.Process(int(pid))
        for proc in [parent, *parent.children(recursive=True)]:
            processes[proc.pid] = proc
    except psutil.NoSuchProcess:
        pass
for proc in processes.values():
    try: proc.terminate()
    except psutil.NoSuchProcess: pass
_, alive = psutil.wait_procs(list(processes.values()), timeout=30)
for proc in alive:
    try: proc.kill()
    except psutil.NoSuchProcess: pass
psutil.wait_procs(alive, timeout=10)
PY
}
cleanup() {
  local exit_code=$?
  stop_trees $evalpid "${pids[@]}" || true
  # Only this shard's tagged desktops are eligible for emergency cleanup.
  "$PY" - <<'PY'
import boto3, os
e = boto3.client('ec2', region_name=os.environ['AWS_REGION'])
r = e.describe_instances(Filters=[{'Name':'tag:Experiment','Values':[os.environ['BASELINE_EXPERIMENT']]}, {'Name':'image-id','Values':['ami-0d23263edb96951d8']}, {'Name':'instance-state-name','Values':['running','pending','stopped']}])
ids = [i['InstanceId'] for r in r['Reservations'] for i in r['Instances']]
if ids: e.terminate_instances(InstanceIds=ids)
PY
  date -u +%FT%TZ > "$OUT/finished-at-$SHARD.txt"
  echo "$exit_code" > "$OUT/suite-exit-code-$SHARD.txt"
  # Leave a short collection window, then stop the host whatever the outcome.
  sudo systemd-run --on-active=10min /usr/sbin/shutdown -h now || sudo shutdown -h +10
}
trap cleanup EXIT
# CUDA graphs speed up decoding but are untested for these checkpoints on this
# vLLM build; fall back to the original eager mode if startup or smoke fails.
start_server() {
  local repo=$1 revision=$2 name=$3 envs=$4
  for mode in graphs eager; do
    local extra=()
    [ "$mode" = eager ] && extra=(--enforce-eager)
    setsid "$SERVE" serve "$repo" --revision "$revision" \
      --served-model-name "$name" --host 127.0.0.1 --port 8000 \
      --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization 0.90 \
      --max-model-len 131072 --max-num-seqs "$envs" --max-num-batched-tokens 16384 \
      --limit-mm-per-prompt '{"image":6,"video":0}' \
      --mm-encoder-tp-mode data --chat-template-content-format openai \
      "${extra[@]}" > "$OUT/serve-$name-$mode.log" 2>&1 &
    local pid=$!
    pids+=("$pid")
    for ((j=0;j<360;j++)); do
      kill -0 "$pid" 2>/dev/null || break
      if curl -fsS "http://127.0.0.1:8000/v1/models" > "$OUT/endpoint-$name.json" 2>/dev/null; then
        if "$PY" "$HOME/research/scripts/osworld_baseline.py" --smoke \
            --model "$name" --base-url "http://127.0.0.1:8000/v1" --result-dir "$OUT"; then
          echo "$mode" > "$OUT/serving-mode-$name.txt"
          return
        fi
        break
      fi
      sleep 5
    done
    echo "Server start ($mode) failed for $name; see serve-$name-$mode.log"
    stop_trees "$pid"
    pids=()
  done
  return 1
}
# One retry pass for infrastructure errors; failed attempts are archived, and
# evaluated tasks (including model failures) are never repeated.
eval_model() {
  local name=$1 envs=$2; shift 2
  for attempt in 1 2; do
    setsid "$PY" "$HOME/research/scripts/osworld_baseline.py" --model "$name" \
      --base-url "http://127.0.0.1:8000/v1" --result-dir "$OUT" --num-envs "$envs" \
      --max-steps 50 --task-timeout-min 90 --task-ids "$@" >> "$OUT/eval-$name-$SHARD.log" 2>&1 &
    evalpid=$!
    if wait "$evalpid"; then evalpid=""; return; fi
    evalpid=""
    [ "$attempt" = 2 ] && { echo "$name still has infrastructure errors; see report"; return; }
    for t in "$@"; do
      for s in "$OUT/$name"/*/"$t"/status.json; do
        [ -f "$s" ] || continue
        if grep -q '"infrastructure_error"' "$s"; then
          d=$(dirname "$s"); a="$OUT/_infrastructure_attempts/$name/$(basename "$d")"
          mkdir -p "$a"; mv "$d" "$a/$(date +%s%N)"
          echo "Retrying setup error: $name $(basename "$d")" >> "$OUT/infrastructure-retries-$SHARD.log"
        fi
      done
    done
  done
}
date -u +%FT%TZ > "$OUT/started-at-$SHARD.txt"
for stage in "$@"; do
  read -r name repo revision _ <<< "$stage"
  envs=$(vms_per_gpu "$name")
  var="TASKS_$SHARD"
  if [ -n "${!var:-}" ]; then tasks=${!var}; else
    tasks=$("$PY" -c "import json,sys; print(' '.join(json.load(open(sys.argv[1]))[sys.argv[2]]))" \
      "$HOME/research/task_order.json" "$name"); fi
  start_server "$repo" "$revision" "$name" "$envs"
  # shellcheck disable=SC2086
  eval_model "$name" "$envs" $tasks
  stop_trees "${pids[@]}"
  for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
  pids=()
  sleep 10
done
