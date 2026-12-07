#!/usr/bin/env bash
# Rerun after the 2026-10-24 response-format repair in osworld_baseline.py:
# all 30 Qwen3.8-27B tasks, plus the 4 Qwen3.5-9B tasks whose first response
# hit the same <action>/<tool_call> slip. UI-Mate-9B never hit it. Serving and
# eval settings match run_baseline_models.sh; results go to a new directory.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
export OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
cd "$HOME/OSWorld"
set -a; source .env; set +a
export PYTHONPATH=.:"$HOME/research/vendor"
export DEFAULT_TTL_MINUTES=60
export BASELINE_EXPERIMENT=baseline-multi30-20261024-parserfix
OUT="$HOME/OSWorld/results/$BASELINE_EXPERIMENT"
QWEN35_TASKS="2373b66a-092d-44cb-bfd7-82e86e7a3b4d 58565672-7bfe-48ab-b828-db349231de6b 6d72aad6-187a-4392-a4c4-ed87269c51cf acb0f96b-e27c-44d8-b55f-7cb76609dfcd"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
PY="$HOME/OSWorld/.venv/bin/python"
SERVE="$HOME/baseline-serving/bin/vllm"
cp evaluation_examples/pilot_multi30.json "$OUT/tasks.json"
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions.txt" || cp "$HOME/baseline-serving-versions.txt" "$OUT/serving-versions.txt"
"$PY" - "$OUT" "$QWEN35_TASKS" <<'PY'
import hashlib, json, sys
from pathlib import Path
home = Path.home()
m = json.loads((home / "research/baseline_manifest.json").read_text())
m["date"] = "2026-10-24"
m["rerun_of"] = "baseline-multi30-20261022"
m["rerun_scope"] = {"Qwen3.8-27B": "all 30", "Qwen3.5-9B": sys.argv[2].split()}
m["change"] = "osworld_baseline.normalize_response repairs a missing <action> block / opening <tool_call> tag"
m["sha256"] = {k: hashlib.sha256((home / k).read_bytes()).hexdigest()
               for k in m["sha256"]}
m["sha256"]["research/scripts/rerun_parser_fix.sh"] = hashlib.sha256(
    (home / "research/scripts/rerun_parser_fix.sh").read_bytes()).hexdigest()
(Path(sys.argv[1]) / "manifest.json").write_text(json.dumps(m, indent=2) + "\n")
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
  # Only this rerun's tagged desktops are eligible for emergency cleanup.
  "$PY" - <<'PY'
import boto3, os
e = boto3.client('ec2', region_name=os.environ['AWS_REGION'])
r = e.describe_instances(Filters=[{'Name':'tag:Experiment','Values':[os.environ['BASELINE_EXPERIMENT']]}, {'Name':'image-id','Values':['ami-0d23263edb96951d8']}, {'Name':'instance-state-name','Values':['running','pending','stopped']}])
ids = [i['InstanceId'] for r in r['Reservations'] for i in r['Instances']]
if ids: e.terminate_instances(InstanceIds=ids)
PY
  date -u +%FT%TZ > "$OUT/finished-at.txt"
  echo "$exit_code" > "$OUT/suite-exit-code.txt"
  # Leave a short collection window, then stop the host whatever the outcome.
  sudo systemd-run --on-active=10min /usr/sbin/shutdown -h now || sudo shutdown -h +10
}
trap cleanup EXIT
start_server() {
  local model=$1 revision=$2 fraction=$3 name=$4
  setsid "$SERVE" serve "$model" --revision "$revision" \
    --served-model-name "$name" --host 127.0.0.1 --port 8000 \
    --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization "$fraction" \
    --max-model-len 131072 --max-num-seqs 3 --max-num-batched-tokens 4096 \
    --limit-mm-per-prompt '{"image":6,"video":0}' \
    --mm-encoder-tp-mode data --chat-template-content-format openai \
    --enforce-eager > "$OUT/serve-$name.log" 2>&1 &
  local pid=$!
  pids+=("$pid")
  for ((j=0;j<240;j++)); do
    kill -0 "$pid" 2>/dev/null || { tail -60 "$OUT/serve-$name.log"; return 1; }
    if curl -fsS "http://127.0.0.1:8000/v1/models" > "$OUT/endpoint-$name.json" 2>/dev/null; then
      "$PY" "$HOME/research/scripts/osworld_baseline.py" --smoke \
        --model "$name" --base-url "http://127.0.0.1:8000/v1" --result-dir "$OUT"
      return
    fi
    sleep 5
  done
  echo "Server readiness timed out: $name"
  return 1
}
# One retry pass for infrastructure errors; failed attempts are archived, and
# evaluated tasks (including model failures) are never repeated.
eval_model() {
  local name=$1; shift
  for attempt in 1 2; do
    setsid "$PY" "$HOME/research/scripts/osworld_baseline.py" --model "$name" \
      --base-url "http://127.0.0.1:8000/v1" --result-dir "$OUT" --num-envs 3 \
      --max-steps 50 "$@" >> "$OUT/eval-$name.log" 2>&1 &
    evalpid=$!
    if wait "$evalpid"; then evalpid=""; return; fi
    evalpid=""
    [ "$attempt" = 2 ] && { echo "$name still has infrastructure errors; see report"; return; }
    for s in "$OUT/$name"/multi_apps/*/status.json; do
      if grep -q '"infrastructure_error"' "$s"; then
        d=$(dirname "$s"); a="$OUT/_infrastructure_attempts/$name/$(basename "$d")"
        mkdir -p "$a"; mv "$d" "$a/$(date +%s%N)"
        echo "Retrying setup error: $name $(basename "$d")" >> "$OUT/infrastructure-retries.log"
      fi
    done
  done
}
date -u +%FT%TZ > "$OUT/started-at.txt"
start_server Qwen/Qwen3.5-9B c202236235762e1c871ad0ccb60c8ee5ba337b9a 0.44 Qwen3.5-9B
eval_model Qwen3.5-9B --task-ids $QWEN35_TASKS
stop_trees "${pids[@]}"
for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
pids=()
sleep 10
start_server Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 0.90 Qwen3.8-27B
eval_model Qwen3.8-27B
