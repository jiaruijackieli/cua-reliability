#!/usr/bin/env bash
# Runs ON a GPU host. Constraint Closure Planning with one open model under several verification
# policies, one after another, against the vLLM server this script starts. Same serving, task set,
# task order, step limit and wall-time limit as run_baseline_shard.sh; the baseline run is policy none.
# Usage: run_closure_shard.sh EXP "NAME REPO REVISION [VMS]"
#   POLICIES="none closurefirst pointer" (default) | EXTRA="--graph-samples 3 --graph-review"
#   POLICIES may include none (osworld_baseline.py, results in $OUT/none), pointer (osworld_pointer.py, Pointer's
#   gate + planner + all-tools executor, results in $OUT/pointer; EXTRA is not passed) and closurefirst (the same
#   Pointer harness with constraint closure planning in place of Pointer's planner: osworld_pointer.py
#   --planning closurefirst, results in $OUT/closurefirst; EXTRA is passed). PARALLEL=1 runs the policies
#   at the same time against the one server, splitting its desktops between them (2 arms: 4 + 4)
#   Desktops per GPU are fixed per model in vms_per_gpu.sh (Qwen3.8-27B: 8); VMS, if given, must match it
#   TASKS="id1 id2" to run a subset (default: ~/research/task_order.json for NAME, longest first)
#   QUEUE=ubuntu@IP:DIR QUEUE_HOST=B (one arm: pointer or closurefirst): claim tasks from a queue shared with other hosts
#   (task_queue.py) whenever a desktop is free, instead of TASKS; infrastructure retries happen in the worker
# Stop a run with kill -TERM "$(cat $OUT/run.pid)" (or Ctrl-C in its tmux): evaluators, vLLM and desktops
# are stopped and the host stops 2 min later (its EBS volume, with models and caches, stays). A run that
# ends on its own stops the host after 10 min. KEEP_WARM=1 instead leaves the host and vLLM up, and the
# next run with the same model reuses that server (~/.vllm-warm) instead of reloading it.
# e.g. run_closure_shard.sh closure-multi30-1026 "Qwen3.8-27B Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 8"
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
export OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
cd "$HOME/OSWorld"
set -a; source .env; set +a
export PYTHONPATH=.:"$HOME/research":"$HOME/research/vendor"
export DEFAULT_TTL_MINUTES=150
EXP=$1
read -r NAME REPO REVISION ENVS <<< "$2"
# Runs used 5-20 desktops per GPU before 2026-10-26; now fixed per model, across all arms
source "$HOME/research/scripts/vms_per_gpu.sh"
VMS_PER_GPU=$(vms_per_gpu "$NAME") || exit 2
if [ -n "$ENVS" ] && [ "$ENVS" != "$VMS_PER_GPU" ]; then
  echo "Desktops per GPU are fixed at $VMS_PER_GPU for $NAME (got $ENVS)" >&2; exit 2
fi
POLICIES=${POLICIES:-"none closurefirst pointer"}
EXTRA=${EXTRA:-}
PARALLEL=${PARALLEL:-0}
KEEP_WARM=${KEEP_WARM:-0}
QUEUE=${QUEUE:-}
QUEUE_HOST=${QUEUE_HOST:-$(hostname)}
if [ -n "$QUEUE" ] && [ "$POLICIES" != pointer ] && [ "$POLICIES" != closurefirst ]; then
  echo "QUEUE is only for POLICIES=pointer or POLICIES=closurefirst" >&2; exit 2
fi
WARM_FILE="$HOME/.vllm-warm"  # "NAME REVISION SEQS MODE PID" of a server left running for the next run
STOPPED=0
SEQS=$VMS_PER_GPU
ARMS=1
[ "$PARALLEL" = 1 ] && ARMS=$(wc -w <<< "$POLICIES")
if [ "$ARMS" -gt "$VMS_PER_GPU" ]; then echo "$ARMS parallel arms > $VMS_PER_GPU desktops" >&2; exit 2; fi
# Desktops for arm I (0-based): the first VMS_PER_GPU % ARMS arms get one more
arm_envs() { echo $((VMS_PER_GPU / ARMS + ($1 < VMS_PER_GPU % ARMS ? 1 : 0))); }
export BASELINE_EXPERIMENT="$EXP"  # desktop tag: cleanup only touches this run's VMs
OUT="$HOME/OSWorld/results/$EXP"
mkdir -p "$OUT"
rm -f "$OUT/finished-at.txt" "$OUT/suite-exit-code.txt"
PY="$HOME/OSWorld/.venv/bin/python"
SERVE="$HOME/baseline-serving/bin/vllm"
cp evaluation_examples/pilot_multi30.json "$OUT/tasks.json"
"$HOME/baseline-serving/bin/python" -m pip freeze 2>/dev/null > "$OUT/serving-versions.txt" || cp "$HOME/baseline-serving-versions.txt" "$OUT/serving-versions.txt"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu.txt"
printf '%s\n' "model=$NAME repo=$REPO revision=$REVISION vms_per_gpu=$VMS_PER_GPU" "policies=$POLICIES" "parallel=$PARALLEL" "extra=$EXTRA" "queue=$QUEUE host=$QUEUE_HOST" \
  > "$OUT/run.txt"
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
  # Finish cleaning up even if interrupted again or the tmux pane closes
  trap '' INT TERM HUP
  local warm=0
  if [ "$KEEP_WARM" = 1 ] && [ -f "$WARM_FILE" ]; then warm=1; fi
  if [ "$warm" = 1 ]; then stop_trees "${evalpids[@]}" || true
  else stop_trees "${evalpids[@]}" "${pids[@]}" || true; rm -f "$WARM_FILE"; fi
  local dirs=()
  for policy in $POLICIES; do [ "$policy" != pointer ] && [ -d "$OUT/$policy/$NAME" ] && dirs+=("$OUT/$policy/$NAME"); done
  [ ${#dirs[@]} -gt 0 ] && "$PY" "$HOME/research/scripts/closure_report.py" "${dirs[@]}" > "$OUT/report.md" 2>&1 || true
  [ -d "$OUT/pointer/$NAME" ] && "$PY" "$HOME/research/scripts/pointer_report.py" "$OUT/pointer/$NAME" "${dirs[@]}" \
    > "$OUT/pointer-report.md" 2>&1 || true
  # A failed EC2 call must not end cleanup early (set -e): the host would never stop
  "$PY" - <<'PY' || echo "Desktop cleanup failed; terminate tag Experiment=$EXP by hand"
import boto3, os
e = boto3.client('ec2', region_name=os.environ['AWS_REGION'])
r = e.describe_instances(Filters=[{'Name':'tag:Experiment','Values':[os.environ['BASELINE_EXPERIMENT']]}, {'Name':'image-id','Values':['ami-0d23263edb96951d8']}, {'Name':'instance-state-name','Values':['running','pending','stopped']}])
ids = [i['InstanceId'] for r in r['Reservations'] for i in r['Instances']]
if ids: e.terminate_instances(InstanceIds=ids)
PY
  date -u +%FT%TZ > "$OUT/finished-at.txt"
  echo "$exit_code" > "$OUT/suite-exit-code.txt"
  if [ "$warm" = 1 ]; then
    echo "vLLM left running for the next run: $(cat "$WARM_FILE")"
  else
    # A stopped run's host is idle at once; 2 min leaves the collector its last sync
    local delay=10
    [ "$STOPPED" = 1 ] && delay=2
    sudo systemd-run --on-active=${delay}min /usr/sbin/shutdown -h now || sudo shutdown -h +$delay
  fi
}
trap cleanup EXIT
# Without these, Ctrl-C in tmux ended the script without running cleanup (2026-10-26), leaving the
# setsid'd evaluators, vLLM and the desktops running. Stop a run with: kill -TERM "$(cat $OUT/run.pid)"
trap 'STOPPED=1; exit 130' INT
trap 'STOPPED=1; exit 143' TERM
trap 'STOPPED=1; exit 129' HUP
echo $$ > "$OUT/run.pid"
# One smoke per arm: none = bare-prompt baseline, pointer = Pointer executor + planner, closurefirst = Pointer
# executor + closure planner
smoke_tests() {
  local args=(--model "$NAME" --base-url "http://127.0.0.1:8000/v1" --result-dir "$OUT/smoke")
  for policy in $POLICIES; do
    case $policy in
      none) "$PY" "$HOME/research/scripts/osworld_baseline.py" --smoke "${args[@]}" || return 1 ;;
      pointer) "$PY" "$HOME/research/scripts/osworld_pointer.py" --smoke "${args[@]}" || return 1 ;;
      # shellcheck disable=SC2086
      closurefirst) "$PY" "$HOME/research/scripts/osworld_pointer.py" --smoke --planning closurefirst "${args[@]}" \
                      $EXTRA || return 1 ;;
      *) echo "Unknown policy $policy" >&2; return 1 ;;
    esac
  done
}
# A server a stopped run left behind, if it serves this model with enough sequences; else it is replaced
reuse_server() {
  [ -f "$WARM_FILE" ] || return 1
  local wname wrev wseqs wmode wpid
  read -r wname wrev wseqs wmode wpid < "$WARM_FILE"
  if [ "$wname $wrev" = "$NAME $REVISION" ] && [ "$wseqs" -ge "$SEQS" ] && kill -0 "$wpid" 2>/dev/null &&
     curl -fsS "http://127.0.0.1:8000/v1/models" > "$OUT/endpoint-$NAME.json" 2>/dev/null && smoke_tests; then
    pids+=("$wpid")
    echo "$wmode (reused warm server pid $wpid, max-num-seqs $wseqs)" > "$OUT/serving-mode-$NAME.txt"
    return
  fi
  echo "Not reusing warm server ($wname $wrev seqs=$wseqs); starting a new one"
  stop_trees "$wpid" || true
  rm -f "$WARM_FILE"
  return 1
}
start_server() {
  reuse_server && return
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
        if smoke_tests; then
          echo "$mode" > "$OUT/serving-mode-$NAME.txt"
          echo "$NAME $REVISION $SEQS $mode $pid" > "$WARM_FILE"
          return
        fi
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
# One retry pass for infrastructure errors; failed attempts are archived, evaluated tasks never repeat.
eval_policy() {
  local policy=$1 envs=$2; shift 2
  # osworld_pointer.py adds the pointer/ or closurefirst/ level itself
  local cmd=("$HOME/research/scripts/osworld_pointer.py" --planning "$policy")
  local dir="$OUT"
  # Baseline = the unmodified harness; same flags except the closure ones
  [ "$policy" = none ] && { cmd=("$HOME/research/scripts/osworld_baseline.py"); dir="$OUT/none"; }
  local extra=$EXTRA
  [ "$policy" = none ] || [ "$policy" = pointer ] && extra=""
  local which=(--task-ids "$@")
  [ -n "$QUEUE" ] && which=(--queue "$QUEUE" --queue-host "$QUEUE_HOST")
  for attempt in 1 2; do
    # shellcheck disable=SC2086
    setsid "$PY" "${cmd[@]}" --model "$NAME" \
      --base-url "http://127.0.0.1:8000/v1" --result-dir "$dir" --num-envs "$envs" \
      --max-steps 50 --task-timeout-min 90 $extra "${which[@]}" >> "$OUT/eval-$policy.log" 2>&1 &
    local evalpid=$!
    evalpids+=("$evalpid")
    if wait "$evalpid"; then return; fi
    { [ "$attempt" = 2 ] || [ -n "$QUEUE" ]; } && { echo "$policy still has infrastructure errors; see report"; return; }
    for t in "$@"; do
      for s in "$OUT/$policy/$NAME"/*/"$t"/status.json; do
        [ -f "$s" ] || continue
        if grep -q '"infrastructure_error"' "$s"; then
          d=$(dirname "$s"); a="$OUT/_infrastructure_attempts/$policy/$(basename "$d")"
          mkdir -p "$a"; mv "$d" "$a/$(date +%s%N)"
          echo "Retrying setup error: $policy $(basename "$d")" >> "$OUT/infrastructure-retries.log"
        fi
      done
    done
  done
}
date -u +%FT%TZ > "$OUT/started-at.txt"
if [ -n "$QUEUE" ]; then tasks=""; elif [ -n "${TASKS:-}" ]; then tasks=$TASKS; else
  tasks=$("$PY" -c "import json,sys; print(' '.join(json.load(open(sys.argv[1]))[sys.argv[2]]))" \
    "$HOME/research/task_order.json" "$NAME"); fi
start_server
if [ "$PARALLEL" = 1 ]; then
  # Each policy in a background subshell; desktops are shared out by the vCPU-quota retry
  policypids=()
  i=0
  for policy in $POLICIES; do
    # shellcheck disable=SC2086
    eval_policy "$policy" "$(arm_envs $i)" $tasks &
    policypids+=("$!")
    i=$((i + 1))
  done
  evalpids+=("${policypids[@]}")
  for pid in "${policypids[@]}"; do wait "$pid" || true; done
else
  for policy in $POLICIES; do
    # shellcheck disable=SC2086
    eval_policy "$policy" "$(arm_envs 0)" $tasks
  done
fi
