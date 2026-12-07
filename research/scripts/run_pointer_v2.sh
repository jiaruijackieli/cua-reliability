#!/usr/bin/env bash
# Runs ON a GPU host. The Pointer arm on OSWorld 2.x (osworld_v2_pointer.py, checkout ~/OSWorld-V2) against the vLLM
# server this script starts. Serving, smoke tests, stop/cleanup behaviour and the one infrastructure-retry pass
# follow run_closure_shard.sh (which stays the OSWorld 1.0 runner); differences: the V2 checkout and venv, the V2 AMI
# in desktop cleanup, a desktop TTL longer than the task wall-time limit, and V2's 500-step budget with checkpoints.
# Usage: run_pointer_v2.sh EXP "NAME REPO REVISION [VMS]"
#   TASKS="001 004" (default research/v2_pointer10.json) | MAX_STEPS=500 | CHECKPOINTS=50,150,300 | TASK_MIN=360
#   POLICY=pointer (default) | closurefirst (same harness, constraint closure planning module)
# Stop with kill -TERM "$(cat $OUT/run.pid)": evaluators, vLLM and desktops are stopped, the host stops 2 min later.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
export OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
V2="$HOME/OSWorld-V2"
cd "$V2"
set -a; source "$HOME/OSWorld/.env"; source "$V2/.env.v2"; set +a
export PYTHONPATH=.:"$HOME/research":"$HOME/research/vendor"
EXP=$1
read -r NAME REPO REVISION ENVS <<< "$2"
source "$HOME/research/scripts/vms_per_gpu.sh"
VMS_PER_GPU=$(vms_per_gpu "$NAME") || exit 2
if [ -n "$ENVS" ] && [ "$ENVS" != "$VMS_PER_GPU" ]; then
  echo "Desktops per GPU are fixed at $VMS_PER_GPU for $NAME (got $ENVS)" >&2; exit 2
fi
MAX_STEPS=${MAX_STEPS:-500}
CHECKPOINTS=${CHECKPOINTS:-50,150,300}
TASK_MIN=${TASK_MIN:-360}
POLICY=${POLICY:-pointer}
# Desktops outlive the task limit by 1 h (setup, final evaluation); EventBridge terminates them after that
export DEFAULT_TTL_MINUTES=$((TASK_MIN + 60))
V2_AMI=ami-01017272139e01feb
export BASELINE_EXPERIMENT="$EXP"
OUT="$V2/results/$EXP"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
PY="$V2/.venv/bin/python"
PY1="$HOME/OSWorld/.venv/bin/python"  # 1.0 venv: osworld_pointer.py --smoke (executor, gate web search, planner)
SERVE="$HOME/baseline-serving/bin/vllm"
STOPPED=0
SEQS=$VMS_PER_GPU
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions.txt" || true
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu.txt"
git -C "$V2" describe --tags --always > "$OUT/osworld-v2-version.txt" 2>&1 || true
printf '%s\n' "model=$NAME repo=$REPO revision=$REVISION vms_per_gpu=$VMS_PER_GPU" "policy=$POLICY benchmark=osworld-v2" \
  "max_steps=$MAX_STEPS checkpoints=$CHECKPOINTS task_min=$TASK_MIN ttl=$DEFAULT_TTL_MINUTES" \
  "release=$OSWORLD_BENCHMARK_RELEASE eval_model=$OSWORLD_EVAL_MODEL_PROVIDER/$OSWORLD_EVAL_MODEL_NAME" > "$OUT/run.txt"
pids=()
evalpids=()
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
  trap '' INT TERM HUP
  stop_trees "${evalpids[@]}" "${pids[@]}" || true
  [ -d "$OUT/$POLICY/$NAME" ] && "$PY" "$HOME/research/scripts/pointer_v2_report.py" "$OUT/$POLICY/$NAME" \
    > "$OUT/report.md" 2>&1 || true
  V2_AMI=$V2_AMI "$PY" - <<'PY' || echo "Desktop cleanup failed; terminate tag Experiment=$EXP by hand"
import boto3, os
e = boto3.client('ec2', region_name=os.environ['AWS_REGION'])
r = e.describe_instances(Filters=[{'Name':'tag:Experiment','Values':[os.environ['BASELINE_EXPERIMENT']]}, {'Name':'image-id','Values':[os.environ['V2_AMI']]}, {'Name':'instance-state-name','Values':['running','pending','stopped']}])
ids = [i['InstanceId'] for r in r['Reservations'] for i in r['Instances']]
if ids: e.terminate_instances(InstanceIds=ids)
print('terminated desktops:', ids)
PY
  date -u +%FT%TZ > "$OUT/finished-at.txt"
  echo "$exit_code" > "$OUT/suite-exit-code.txt"
  local delay=10
  [ "$STOPPED" = 1 ] && delay=2
  sudo systemd-run --on-active=${delay}min /usr/sbin/shutdown -h now || sudo shutdown -h +$delay
}
trap cleanup EXIT
trap 'STOPPED=1; exit 130' INT
trap 'STOPPED=1; exit 143' TERM
trap 'STOPPED=1; exit 129' HUP
echo $$ > "$OUT/run.pid"
smoke_tests() {
  "$PY1" "$HOME/research/scripts/osworld_pointer.py" --smoke --model "$NAME" --base-url "http://127.0.0.1:8000/v1" \
    --result-dir "$OUT/smoke" --planning "$POLICY" || return 1
  "$PY" "$HOME/research/scripts/osworld_v2_pointer.py" --check --model "$NAME" --base-url "http://127.0.0.1:8000/v1" \
    --result-dir "$OUT/smoke" --planning "$POLICY" ${TASKS:+--tasks $TASKS} || return 1
}
start_server() {
  for mode in graphs eager; do
    local extra=()
    [ "$mode" = eager ] && extra=(--enforce-eager)
    setsid "$SERVE" serve "$REPO" --revision "$REVISION" \
      --served-model-name "$NAME" --host 127.0.0.1 --port 8000 \
      --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization 0.90 \
      --max-model-len 131072 --max-num-seqs "$SEQS" --max-num-batched-tokens 16384 \
      --limit-mm-per-prompt '{"image":6,"video":0}' \
      --mm-encoder-tp-mode data --chat-template-content-format openai \
      "${extra[@]}" > "$OUT/serve-$NAME-$mode.log" 2>&1 &
    local pid=$!
    pids+=("$pid")
    for ((j=0;j<360;j++)); do
      kill -0 "$pid" 2>/dev/null || break
      if curl -fsS "http://127.0.0.1:8000/v1/models" > "$OUT/endpoint-$NAME.json" 2>/dev/null; then
        if smoke_tests; then echo "$mode" > "$OUT/serving-mode-$NAME.txt"; return; fi
        break
      fi
      sleep 5
    done
    echo "Server start ($mode) failed for $NAME; see serve-$NAME-$mode.log"
    stop_trees "$pid"
    pids=()
  done
  return 1
}
date -u +%FT%TZ > "$OUT/started-at.txt"
start_server
# One retry pass for infrastructure errors; failed attempts are archived, evaluated tasks never repeat
for attempt in 1 2; do
  # shellcheck disable=SC2086
  setsid "$PY" "$HOME/research/scripts/osworld_v2_pointer.py" --model "$NAME" --base-url "http://127.0.0.1:8000/v1" \
    --result-dir "$OUT" --num-envs "$VMS_PER_GPU" --max-steps "$MAX_STEPS" --checkpoint-steps "$CHECKPOINTS" \
    --task-timeout-min "$TASK_MIN" --planning "$POLICY" ${TASKS:+--tasks $TASKS} >> "$OUT/eval-$POLICY.log" 2>&1 &
  evalpid=$!
  evalpids+=("$evalpid")
  if wait "$evalpid"; then break; fi
  [ "$attempt" = 2 ] && { echo "$POLICY still has infrastructure errors; see report"; break; }
  for s in "$OUT/$POLICY/$NAME"/*/*/status.json; do
    [ -f "$s" ] || continue
    if grep -q '"infrastructure_error"' "$s"; then
      d=$(dirname "$s"); a="$OUT/_infrastructure_attempts/$POLICY/$(basename "$d")"
      mkdir -p "$a"; mv "$d" "$a/$(date +%s%N)"
      echo "Retrying setup error: $(basename "$d")" >> "$OUT/infrastructure-retries.log"
    fi
  done
done
