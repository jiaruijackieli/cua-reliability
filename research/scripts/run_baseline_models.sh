#!/usr/bin/env bash
# The two 9B models share the GPU concurrently; the 27B uses it afterward.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
export OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
cd "$HOME/OSWorld"
set -a; source .env; set +a
export PYTHONPATH=.:"$HOME/research/vendor"
export DEFAULT_TTL_MINUTES=60
OUT="$HOME/OSWorld/results/baseline-multi30-20261022"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
cp "$HOME/research/baseline_manifest.json" "$OUT/manifest.json"
cp evaluation_examples/pilot_multi30.json "$OUT/tasks.json"
cp "$HOME/baseline-serving-versions.txt" "$OUT/serving-versions.txt"
PY="$HOME/OSWorld/.venv/bin/python"
SERVE="$HOME/baseline-serving/bin/vllm"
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
  stop_trees "${evalpids[@]}" "${pids[@]}" || true
  "$PY" "$HOME/research/scripts/baseline_report.py" "$OUT" || true
  # Only this experiment's tagged desktops are eligible for emergency cleanup.
  "$PY" - <<'PY'
import boto3, os
e = boto3.client('ec2', region_name=os.environ['AWS_REGION'])
r = e.describe_instances(Filters=[{'Name':'tag:Experiment','Values':['baseline-multi30-20261022']}, {'Name':'image-id','Values':['ami-0d23263edb96951d8']}, {'Name':'instance-state-name','Values':['running','pending','stopped']}])
ids = [i['InstanceId'] for r in r['Reservations'] for i in r['Instances']]
if ids: e.terminate_instances(InstanceIds=ids)
PY
  date -u +%FT%TZ > "$OUT/finished-at.txt"
  echo "$exit_code" > "$OUT/suite-exit-code.txt"
  # A scheduled shutdown blocks SSH immediately when <=5 minutes away. A
  # transient timer leaves a collection/debugging window before stopping.
  if [ "$exit_code" -eq 0 ]; then
    if sudo systemd-run --on-active=2min /usr/sbin/shutdown -h now; then
      sudo shutdown -c
    fi
  fi
}
trap cleanup EXIT
start_server() {
  local model=$1 revision=$2 port=$3 fraction=$4 name=$5
  setsid "$SERVE" serve "$model" --revision "$revision" \
    --served-model-name "$name" --host 127.0.0.1 --port "$port" \
    --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization "$fraction" \
    --max-model-len 131072 --max-num-seqs 3 --max-num-batched-tokens 4096 \
    --limit-mm-per-prompt '{"image":6,"video":0}' \
    --mm-encoder-tp-mode data --chat-template-content-format openai \
    --enforce-eager > "$OUT/serve-$name.log" 2>&1 &
  local pid=$!
  pids+=("$pid")
  for ((j=0;j<240;j++)); do
    kill -0 "$pid" 2>/dev/null || { tail -60 "$OUT/serve-$name.log"; return 1; }
    if curl -fsS "http://127.0.0.1:$port/v1/models" > "$OUT/endpoint-$name.json" 2>/dev/null; then
      "$PY" "$HOME/research/scripts/osworld_baseline.py" --smoke \
        --model "$name" --base-url "http://127.0.0.1:$port/v1" --result-dir "$OUT"
      return
    fi
    sleep 5
  done
  echo "Server readiness timed out: $name"
  return 1
}
eval_model() {
  local name=$1 port=$2
  setsid "$PY" "$HOME/research/scripts/osworld_baseline.py" --model "$name" \
    --base-url "http://127.0.0.1:$port/v1" --result-dir "$OUT" --num-envs 3 \
    --max-steps 50 > "$OUT/eval-$name.log" 2>&1 &
  EVAL_PID=$!
  evalpids+=("$EVAL_PID")
}
date -u +%FT%TZ > "$OUT/started-at.txt"
start_server Qwen/Qwen3.5-9B c202236235762e1c871ad0ccb60c8ee5ba337b9a 8000 0.44 Qwen3.5-9B
start_server tencent/UI-Mate-9B 05dd5f2975195a5bb03d4363e8767f12158c8421 8001 0.44 UI-Mate-9B
"$HOME/baseline-serving/bin/hf" download Qwen/Qwen3.8-27B --revision 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 > "$OUT/download-qwen38.log" 2>&1 &
download27=$!
eval_model Qwen3.5-9B 8000
eval1=$EVAL_PID
eval_model UI-Mate-9B 8001
eval2=$EVAL_PID
wait "$eval1" || echo 'Qwen3.5 has infrastructure errors; see report'
wait "$eval2" || echo 'UI-Mate has infrastructure errors; see report'
evalpids=()
stop_trees "${pids[@]}"
for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
pids=()
sleep 10
wait "$download27" || echo 'Qwen3.8 prefetch failed; serving will retry the download'
start_server Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 8000 0.90 Qwen3.8-27B
eval_model Qwen3.8-27B 8000
wait "$EVAL_PID" || echo 'Qwen3.8 has infrastructure errors; see report'
evalpids=()
