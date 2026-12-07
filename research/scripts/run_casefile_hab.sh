#!/usr/bin/env bash
# Runs ON a GPU host. The casefile arm on HealthAdminBench v3 (research/scripts/hab_casefile.py): harvest, operator
# and audits on the open model this script serves with vLLM, only the planner on Claude Opus 5.5 (Bedrock), against the v3
# portals (next start, :3002) it starts. Serving, smoke tests and stop/cleanup follow run_pointer_hab.sh; no client VMs
# (each task is a headless Chromium on this host). Casefile always adds HAB's benchmark-date line.
# Usage: run_casefile_hab.sh EXP "NAME REPO REVISION [ENVS]"    (TASKS_FILE=research/hab_dev30.json, TASK_MIN=180,
#        PLANNER=claude|open: open puts the planner on the open model too, so no role uses Claude;
#        V3_RULES=0 drops the two v3 playbook rules)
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
TASKS_FILE=${TASKS_FILE:-$HOME/research/hab_dev30.json}
TASK_MIN=${TASK_MIN:-180}
PLANNER=${PLANNER:-claude}
V3_RULES=${V3_RULES:-1}  # 0: playbook without the two v3 rules (ablation)
case "$PLANNER" in claude) PLANNER_MODEL=global.anthropic.claude-opus-5-5 ;; open) PLANNER_MODEL=$NAME ;;
  *) echo "PLANNER must be claude or open (got $PLANNER)" >&2; exit 2 ;; esac
OUT="$HOME/hab-results/$EXP"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
PY="$HAB/.venv/bin/python"
SERVE="$HOME/baseline-serving/bin/vllm"
STOPPED=0
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions.txt" || true
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu.txt"
git -C "$HAB" rev-parse HEAD > "$OUT/hab-commit.txt" 2>&1 || true
printf '%s\n' "open_model=$NAME repo=$REPO revision=$REVISION envs=$VMS_PER_GPU" "arm=casefile planner=$PLANNER_MODEL benchmark=HealthAdminBench-v3 benchmark_date=1 v3_rules=$V3_RULES" \
  "prompt=general observation=both action_space=dom step_cap=HAB-per-task task_min=$TASK_MIN" \
  "judge=bedrock/global.openai.gpt-5.4 tasks_file=$TASKS_FILE" > "$OUT/run.txt"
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
  [ -f "$OUT/finished-at.txt" ] || date -u +%FT%TZ > "$OUT/finished-at.txt"
  [ -d "$OUT/casefile" ] && "$PY" "$HOME/research/scripts/casefile_hab_report.py" "$OUT" > "$OUT/report.md" 2>&1 || true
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
  mkdir -p "$OUT/smoke"
  "$PY" "$HOME/research/scripts/hab_casefile.py" --check --executor-model "$NAME" \
    --executor-base-url "http://127.0.0.1:8000/v1" --result-dir "$OUT/smoke" --tasks-file "$TASKS_FILE" || return 1
  # Operator route: one operator_step answer from the served model, parsed as casefile does
  (cd "$HAB" && PYTHONPATH="$HAB:$HOME/research:$HOME/research/vendor" "$PY" "$HOME/research/scripts/casefile_operator_smoke.py" \
    --model "$NAME" --base-url "http://127.0.0.1:8000/v1" $([ "$PLANNER" = open ] && echo --planner) \
    > "$OUT/smoke/operator.log" 2>&1) || return 1
  # Judge route: the random agent for 1 step on one task, scored by gpt-5.4 on Bedrock
  (cd "$HAB" && HAB_ROOT="$HAB" PYTHONPATH="$HAB:$HOME/research:$HOME/research/vendor" \
    HAB_JUDGE_USAGE_FILE="$OUT/smoke/judge-usage.jsonl" "$PY" "$HOME/research/hab_pointer/run_task.py" -m random \
    --tasks benchmark/v3/tasks/dme/fax-easy-1.json -p general -o axtree_only --max-steps 1 --max-retries 0 \
    --url http://localhost:3002 --output "$OUT/smoke/hab-judge" > "$OUT/smoke/judge.log" 2>&1) || return 1
  grep -q "LLM judge: global.openai.gpt-5.4 via bedrock" "$OUT/smoke/judge.log" || return 1
  ! grep -q "JudgeUnavailable\|No GPT API key" "$OUT/smoke/judge.log" || return 1
  [ -s "$OUT/smoke/judge-usage.jsonl" ] || return 1
}
start_server() {
  for mode in graphs eager; do
    local extra=()
    [ "$mode" = eager ] && extra=(--enforce-eager)
    setsid "$SERVE" serve "$REPO" --revision "$REVISION" \
      --served-model-name "$NAME" --host 127.0.0.1 --port 8000 \
      --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization 0.90 \
      --max-model-len 131072 --max-num-seqs "$VMS_PER_GPU" --max-num-batched-tokens 16384 \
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
start_server
"$PY" "$HOME/research/scripts/hab_casefile.py" --executor-model "$NAME" --executor-base-url "http://127.0.0.1:8000/v1" \
  --result-dir "$OUT" --num-envs "$VMS_PER_GPU" --tasks-file "$TASKS_FILE" --task-timeout-min "$TASK_MIN" \
  --planner "$PLANNER" --v3-rules "$V3_RULES" >> "$OUT/eval-casefile.log" 2>&1 &
evalpid=$!
pids+=("$evalpid")
wait "$evalpid"
