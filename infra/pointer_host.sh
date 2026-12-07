#!/usr/bin/env bash
# Prepare / start one host of a pointer run whose hosts share one task queue (infra/.pointer_hosts.json;
# research/scripts/task_queue.py). The queue lives on the config's queue_host (A).
# Usage: infra/pointer_host.sh push|freeze|prewarm|queue-init|run HOST
#   push       back up the host's ~/research, then copy local research/ (no results), the task lists and
#              OSWorld/.env over tar+ssh (macOS openrsync skipped multi-source copies), install parallel-web, and
#              give the host the ssh key it claims from the queue host with
#   freeze     package lists of both venvs -> infra/.freeze-HOST-*.txt (hosts from different AMIs must match)
#   prewarm    read the model, venvs and vLLM cache once: a volume made from a snapshot loads lazily (~8 MB/s)
#   queue-init (queue host only) the queue of all pilot_multi30 tasks, longest first (task_order.json)
#   run        7 h hard-stop timer, then run_closure_shard.sh POLICIES=<config policy, default pointer> claiming from the queue in tmux
#              'pointer' (log ~/pointer-run.log), as experiment EXP-HOST (own desktop tag for cleanup)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CMD=$1 HOST=$2
CONF="$ROOT/infra/.pointer_hosts.json"
conf() { python3 -c "import json,sys; c=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))" "$CONF" "$1"; }
IP=$(conf "c['hosts']['$HOST']['ip']")
EXP=$(conf "c['experiment']")
QHOST=$(conf "c['queue_host']")
POLICY=$(conf "c.get('policy', 'pointer')")  # the arm the hosts run: pointer or closurefirst
QDIR="/home/ubuntu/pointer-queue/$EXP"
SSH=(ssh -i "$HOME/.ssh/osworld-host.pem" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new "ubuntu@$IP")
MODEL="Qwen3.8-27B Qwen/Qwen3.8-27B 1d4bf0f2ff6012fd82039f2fa52739d0dd7c60c0 8"
case $CMD in
  push)
    "${SSH[@]}" "tar czf ~/research-backup-$(date -u +%Y%m%d%H%M)-pre-$EXP.tgz --exclude=__pycache__ research"
    COPYFILE_DISABLE=1 tar --no-mac-metadata -czf - -C "$ROOT" --exclude=__pycache__ --exclude='._*' --exclude=.pytest_cache \
      --exclude=research/testing_results --exclude=research/sim_results research \
      OSWorld/evaluation_examples/pilot_multi30.json OSWorld/evaluation_examples/test_all.json \
      OSWorld/evaluation_examples/test_nogdrive.json OSWorld/evaluation_examples/test_small.json OSWorld/.env |
      "${SSH[@]}" "tar xzf - -C ~"
    "${SSH[@]}" "cd ~/OSWorld && ~/.local/bin/uv pip install -q parallel-web==1.3.7 && .venv/bin/python -c 'import parallel'"
    "${SSH[@]}" "umask 077; cat > ~/.ssh/osworld-host.pem" < "$HOME/.ssh/osworld-host.pem"
    ;;
  freeze)
    "${SSH[@]}" "~/.local/bin/uv pip freeze --python ~/OSWorld/.venv/bin/python" > "$ROOT/infra/.freeze-$HOST-osworld.txt"
    "${SSH[@]}" "~/.local/bin/uv pip freeze --python ~/baseline-serving/bin/python" > "$ROOT/infra/.freeze-$HOST-serving.txt"
    wc -l "$ROOT/infra/.freeze-$HOST-"*.txt
    ;;
  prewarm)
    "${SSH[@]}" 'cd ~ && D=".cache/huggingface/hub/models--Qwen--Qwen3.8-27B OSWorld/.venv baseline-serving .cache/vllm"
      find $D -type f -size +64M -printf "%s %p\n" | while read -r s p; do
        for ((i = 0; i < (s + 268435455) / 268435456; i++)); do echo "$i $p"; done; done |
        xargs -P 64 -n 2 sh -c '\''dd if="$1" of=/dev/null bs=4M skip=$(($0 * 64)) count=64 status=none'\''
      find $D -type f -size -65M -print0 | xargs -0 -P 64 -n 200 cat > /dev/null; echo prewarmed'
    ;;
  queue-init)
    [ "$HOST" = "$QHOST" ] || { echo "the queue lives on $QHOST" >&2; exit 2; }
    "${SSH[@]}" "python3 -c 'import json; m=json.load(open(\"OSWorld/evaluation_examples/pilot_multi30.json\"));
d={t: k for k, v in m.items() for t in v}; print(\" \".join(d[t] + \"/\" + t for t in json.load(open(\"research/task_order.json\"))[\"Qwen3.8-27B\"]))' |
      xargs python3 ~/research/scripts/task_queue.py init $QDIR && python3 ~/research/scripts/task_queue.py status $QDIR"
    ;;
  run)
    QUEUE=$QDIR
    [ "$HOST" = "$QHOST" ] || QUEUE="ubuntu@$(conf "c['hosts']['$QHOST']['private_ip']"):$QDIR"
    "${SSH[@]}" "sudo systemd-run --unit pointer30-hard-stop --on-active=7h /usr/sbin/shutdown -h now &&
      tmux new -d -s pointer \"QUEUE='$QUEUE' QUEUE_HOST=$HOST POLICIES=$POLICY bash ~/research/scripts/run_closure_shard.sh $EXP-$HOST '$MODEL' > ~/pointer-run.log 2>&1\""
    ;;
  *) echo "unknown command $CMD" >&2; exit 2 ;;
esac
