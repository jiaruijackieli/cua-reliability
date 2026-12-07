#!/usr/bin/env bash
# Runs ON a GPU host. The Pointer arm on HealthAdminBench v3 (research/scripts/hab_pointer.py) against the vLLM
# server and the v3 portals (next start, :3002) this script starts. Serving, smoke tests and stop/cleanup follow
# run_pointer_v2.sh; there are no client VMs (each task is a headless Chromium on this host).
# Usage: run_pointer_hab.sh EXP "NAME REPO REVISION [ENVS]"     (TASKS_FILE=research/hab_pointer10.json, TASK_MIN=180,
#        POLICIES="pointer" or "closurefirst" or "closurefirst pointer" (arms interleaved), BENCHMARK_DATE=1 adds HAB's
#        benchmark-date line to the instruction)
#        POLICIES with "observer" (hab_pointer/observer_agent.py) also needs the GUI observer model:
#          OBSERVER="NAME REPO REVISION" (default UI-Mate-9B) served on this GPU at :8001 with OBSERVER_GPU_UTIL (0.24),
#          the executor then at THINKER_GPU_UTIL (0.66) and THINKER_MAX_LEN (96000; passed to the agent as its context
#          size so compaction keeps its 0.75 trigger); or OBSERVER_URL=http://HOST:PORT/v1 = an observer served
#          elsewhere, and the executor keeps 0.90 / 131072. With OBSERVER_HOST=PRIVATE_IP as well (observer served by
#          scripts/serve_observer.sh on a second GPU host), this script keeps an ssh tunnel localhost:8001 -> that
#          host's 127.0.0.1:8001 (the security group allows only 22) and stops that host when the run ends.
# Stop with kill -TERM "$(cat $OUT/run.pid)": tasks, vLLM and portals are stopped, the host stops 2 min later.
set -euo pipefail
export PATH="$HOME/node/bin:$HOME/.local/bin:$PATH"
export OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
HAB="$HOME/HealthAdminBench"
set -a; source "$HOME/OSWorld/.env"; set +a
export AWS_REGION=${AWS_REGION:-us-east-1}
EXP=$1
read -r NAME REPO REVISION ENVS <<< "$2"
source "$HOME/research/scripts/vms_per_gpu.sh"
VMS_PER_GPU=$(vms_per_gpu "$NAME") || exit 2
if [ -n "$ENVS" ] && [ "$ENVS" != "$VMS_PER_GPU" ]; then
  echo "Envs per GPU are fixed at $VMS_PER_GPU for $NAME (got $ENVS)" >&2; exit 2
fi
TASKS_FILE=${TASKS_FILE:-$HOME/research/hab_pointer10.json}
TASK_MIN=${TASK_MIN:-180}
POLICIES=${POLICIES:-pointer}
BENCHMARK_DATE=${BENCHMARK_DATE:-0}
OBSERVER_ARM=0
[[ " $POLICIES " == *" observer"* ]] && OBSERVER_ARM=1  # observer, observer-both, observer-lead
read -r OBS_NAME OBS_REPO OBS_REVISION <<< "${OBSERVER:-UI-Mate-9B tencent/UI-Mate-9B 05dd5f2975195a5bb03d4363e8767f12158c8421}"
OBSERVER_GPU_UTIL=${OBSERVER_GPU_UTIL:-0.24}
OBS_FLAGS=()
if [ "$OBSERVER_ARM" = 1 ] && [ -z "${OBSERVER_URL:-}" ]; then  # co-located observer: the executor gives up memory
  THINKER_GPU_UTIL=${THINKER_GPU_UTIL:-0.66}
  MAX_LEN=${THINKER_MAX_LEN:-96000}
else
  THINKER_GPU_UTIL=${THINKER_GPU_UTIL:-0.90}
  MAX_LEN=${THINKER_MAX_LEN:-131072}
fi
if [ "$OBSERVER_ARM" = 1 ]; then
  OBS_FLAGS=(--observer-url "${OBSERVER_URL:-http://127.0.0.1:8001/v1}" --observer-model "$OBS_NAME" --context-tokens "$MAX_LEN")
fi
DATE_FLAG=()
[ "$BENCHMARK_DATE" = 1 ] && DATE_FLAG=(--benchmark-date)
OUT="$HOME/hab-results/$EXP"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
PY="$HAB/.venv/bin/python"
PY1="$HOME/OSWorld/.venv/bin/python"  # 1.0 venv: osworld_pointer.py --smoke (executor, gate web search, planner)
SERVE="$HOME/baseline-serving/bin/vllm"
STOPPED=0
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions.txt" || true
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu.txt"
git -C "$HAB" rev-parse HEAD > "$OUT/hab-commit.txt" 2>&1 || true
printf '%s\n' "model=$NAME repo=$REPO revision=$REVISION envs=$VMS_PER_GPU" "policy=$POLICIES benchmark=HealthAdminBench-v3 benchmark_date=$BENCHMARK_DATE" \
  "prompt=general observation=screenshot_only step_cap=HAB-per-task task_min=$TASK_MIN" \
  "judge=bedrock/global.openai.gpt-5.4 tasks_file=$TASKS_FILE" \
  "executor gpu_util=$THINKER_GPU_UTIL max_len=$MAX_LEN" \
  "observer_arm=$OBSERVER_ARM observer=$OBS_NAME $OBS_REPO $OBS_REVISION url=${OBSERVER_URL:-local:8001 util $OBSERVER_GPU_UTIL}" > "$OUT/run.txt"
pids=()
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
  stop_trees "${pids[@]}" || true
  local roots=()
  for p in $POLICIES; do [ -d "$OUT/$p/$NAME" ] && roots+=("$OUT/$p/$NAME"); done
  [ ${#roots[@]} -gt 0 ] && "$PY" "$HOME/research/scripts/pointer_hab_report.py" "${roots[@]}" > "$OUT/report.md" 2>&1 || true
  if [ -n "${OBSERVER_HOST:-}" ]; then  # the observer GPU host stops with this run
    ssh -i "$HOME/.ssh/osworld-host.pem" -o BatchMode=yes -o ConnectTimeout=10 "ubuntu@$OBSERVER_HOST" \
      "sudo systemd-run --on-active=1min /usr/sbin/shutdown -h now" > "$OUT/observer-stop.log" 2>&1 || true
  fi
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
start_portals() {
  (cd "$HAB/benchmark/v3/portals" && setsid npm run start > "$OUT/portals.log" 2>&1) &
  pids+=("$!")
  for ((j=0;j<60;j++)); do
    curl -fsS -o /dev/null http://localhost:3002/emr/dme && return 0
    sleep 2
  done
  echo "v3 portals did not start; see portals.log"; return 1
}
smoke_tests() {
  "$PY1" "$HOME/research/scripts/osworld_pointer.py" --smoke --model "$NAME" --base-url "http://127.0.0.1:8000/v1" \
    --result-dir "$OUT/smoke" --planning pointer || return 1
  "$PY" "$HOME/research/scripts/hab_pointer.py" --check --model "$NAME" --base-url "http://127.0.0.1:8000/v1" \
    --result-dir "$OUT/smoke" --tasks-file "$TASKS_FILE" --planning $POLICIES "${DATE_FLAG[@]}" "${OBS_FLAGS[@]}" || return 1
  # Judge route: the random agent for 1 step on one task, scored by gpt-5.4 on Bedrock
  (cd "$HAB" && HAB_ROOT="$HAB" PYTHONPATH="$HAB:$HOME/research:$HOME/research/vendor" \
    HAB_JUDGE_USAGE_FILE="$OUT/smoke/judge-usage.jsonl" "$PY" "$HOME/research/hab_pointer/run_task.py" -m random \
    --tasks benchmark/v3/tasks/dme/fax-easy-1.json -p general -o axtree_only --max-steps 1 --max-retries 0 \
    --url http://localhost:3002 --output "$OUT/smoke/hab-judge" > "$OUT/smoke/judge.log" 2>&1) || return 1
  grep -q "LLM judge: global.openai.gpt-5.4 via bedrock" "$OUT/smoke/judge.log" || return 1
  ! grep -q "JudgeUnavailable\|No GPT API key" "$OUT/smoke/judge.log" || return 1
  [ -s "$OUT/smoke/judge-usage.jsonl" ] || return 1
}
start_observer() {  # the observer arm's GUI model on this GPU (:8001); started before the executor
  [ "$OBSERVER_ARM" = 1 ] || return 0
  if [ -n "${OBSERVER_URL:-}" ]; then
    if [ -n "${OBSERVER_HOST:-}" ]; then  # tunnel to the observer host, reconnecting if it drops
      (setsid bash -c "while true; do ssh -i $HOME/.ssh/osworld-host.pem -N -o BatchMode=yes -o ExitOnForwardFailure=yes \
        -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -o StrictHostKeyChecking=accept-new \
        -L 8001:127.0.0.1:8001 ubuntu@$OBSERVER_HOST; echo \"\$(date -u +%T) tunnel exited \$?\"; sleep 5; done" \
        > "$OUT/observer-tunnel.log" 2>&1) &
      pids+=("$!")
    fi
    for ((j=0;j<240;j++)); do  # the observer server may still be loading
      curl -fsS "${OBSERVER_URL%/}/models" > "$OUT/endpoint-$OBS_NAME.json" 2>/dev/null && return 0
      sleep 5
    done
    echo "observer $OBSERVER_URL unreachable"; return 1
  fi
  setsid "$SERVE" serve "$OBS_REPO" --revision "$OBS_REVISION" \
    --served-model-name "$OBS_NAME" --host 127.0.0.1 --port 8001 \
    --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization "$OBSERVER_GPU_UTIL" \
    --max-model-len 32768 --max-num-seqs "$VMS_PER_GPU" --max-num-batched-tokens 16384 \
    --limit-mm-per-prompt '{"image":2,"video":0}' \
    --mm-encoder-tp-mode data --chat-template-content-format openai --enforce-eager \
    > "$OUT/serve-$OBS_NAME.log" 2>&1 &
  local pid=$!
  pids+=("$pid")
  for ((j=0;j<360;j++)); do
    kill -0 "$pid" 2>/dev/null || break
    curl -fsS "http://127.0.0.1:8001/v1/models" > "$OUT/endpoint-$OBS_NAME.json" 2>/dev/null && return 0
    sleep 5
  done
  echo "Observer server failed; see serve-$OBS_NAME.log"; return 1
}
start_server() {
  for mode in graphs eager; do
    local extra=()
    [ "$mode" = eager ] && extra=(--enforce-eager)
    setsid "$SERVE" serve "$REPO" --revision "$REVISION" \
      --served-model-name "$NAME" --host 127.0.0.1 --port 8000 \
      --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization "$THINKER_GPU_UTIL" \
      --max-model-len "$MAX_LEN" --max-num-seqs "$VMS_PER_GPU" --max-num-batched-tokens 16384 \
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
  done
  return 1
}
date -u +%FT%TZ > "$OUT/started-at.txt"
start_portals
start_observer
start_server
"$PY" "$HOME/research/scripts/hab_pointer.py" --model "$NAME" --base-url "http://127.0.0.1:8000/v1" \
  --result-dir "$OUT" --num-envs "$VMS_PER_GPU" --tasks-file "$TASKS_FILE" --task-timeout-min "$TASK_MIN" \
  --planning $POLICIES "${DATE_FLAG[@]}" "${OBS_FLAGS[@]}" >> "$OUT/eval-${POLICIES// /-}.log" 2>&1 &
evalpid=$!
pids+=("$evalpid")
wait "$evalpid"
