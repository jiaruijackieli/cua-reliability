#!/bin/bash
# Run probe.py on Qwen3.8-27B, then on Qwen3.5-9B, via host A (vLLM, ssh tunnel on :18000). The host is stopped at the end whatever happens.
set -u
cd "$(dirname "$0")"
IP=$(cat /tmp/hostA_ip)
SSH=(ssh -i "$HOME/.ssh/osworld-host.pem" -o BatchMode=yes -o ConnectTimeout=15 "ubuntu@$IP")
PY=../../OSWorld/.venv/bin/python
LOG=data/qwen_probe.log
stop_host() {
  echo "$(date -u +%T) stopping host A" >> "$LOG"
  (set -a; source ../../OSWorld/.env; set +a; AWS_DEFAULT_REGION=us-east-1 ~/.local/bin/aws ec2 stop-instances \
     --instance-ids "${INSTANCE_ID:?}" --query 'StoppingInstances[].CurrentState.Name' --output text) >> "$LOG" 2>&1
  pkill -f "18000:127.0.0.1:8000" 2>/dev/null
}
trap stop_host EXIT

echo "$(date -u +%T) 27B grid start" >> "$LOG"
PROBE_BASE_URL=http://127.0.0.1:18000/v1 PROBE_WORKERS=12 $PY probe.py Qwen3.8-27B 6 5,20 0,160,320 >> "$LOG" 2>&1
echo "$(date -u +%T) 27B grid done: $(wc -l < data/probe_Qwen3.8-27B.jsonl) rows" >> "$LOG"

# swap to the 9B
"${SSH[@]}" 'for p in $(ps -eo pid,cmd | grep "[v]llm serve" | awk "{print \$1}"); do kill $p; done; sleep 20; nvidia-smi --query-gpu=memory.used --format=csv,noheader' >> "$LOG" 2>&1
"${SSH[@]}" 'cd ~/probe && setsid nohup ~/baseline-serving/bin/vllm serve Qwen/Qwen3.5-9B --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a --served-model-name Qwen3.5-9B --host 127.0.0.1 --port 8000 --dtype bfloat16 --tensor-parallel-size 1 --gpu-memory-utilization 0.90 --max-model-len 131072 --max-num-seqs 16 --max-num-batched-tokens 16384 --limit-mm-per-prompt "{\"image\":0,\"video\":0}" > serve-9B.log 2>&1 < /dev/null &' >/dev/null 2>&1 &
ok=0
for i in $(seq 1 120); do
  curl -fsS -m 5 http://127.0.0.1:18000/v1/models 2>/dev/null | grep -q Qwen3.5-9B && { ok=1; break; }; sleep 10
done
if [ $ok = 0 ]; then echo "$(date -u +%T) 9B server did not come up" >> "$LOG"; "${SSH[@]}" 'tail -20 ~/probe/serve-9B.log' >> "$LOG" 2>&1; exit 1; fi
echo "$(date -u +%T) 9B grid start" >> "$LOG"
PROBE_BASE_URL=http://127.0.0.1:18000/v1 PROBE_WORKERS=12 $PY probe.py Qwen3.5-9B 6 5,20 0,160,320 >> "$LOG" 2>&1
echo "$(date -u +%T) 9B grid done: $(wc -l < data/probe_Qwen3.5-9B.jsonl) rows" >> "$LOG"
