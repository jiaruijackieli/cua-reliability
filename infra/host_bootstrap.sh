#!/usr/bin/env bash
# Runs ON the GPU host (Deep Learning Base AMI, Ubuntu 24.04). Idempotent.
# Installs OSWorld + vLLM, downloads EvoCUA, and starts vLLM as a systemd service.
#   default: EvoCUA-32B on 4 GPUs;  8B: MODEL_ID=meituan/EvoCUA-8B-20260105 ./host_bootstrap.sh
set -euo pipefail
MODEL_ID=${MODEL_ID:-meituan/EvoCUA-32B-20260105}
MODEL_DIR=$HOME/models/$(basename "$MODEL_ID")
TP=$(nvidia-smi -L | wc -l)   # tensor-parallel across all GPUs on the box

command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH=$HOME/.local/bin:$PATH
sudo apt-get update -qq && sudo apt-get install -y -qq git tmux

[ -d ~/OSWorld ] || git clone --depth 1 https://github.com/xlang-ai/OSWorld.git ~/OSWorld
cd ~/OSWorld
git -c url."https://github.com/".insteadOf="git@github.com:" \
  submodule update --init --depth 1 mm_agents/surferH/agp_client
uv sync

# vLLM in its own env, versions per the EvoCUA model card
[ -d ~/vllm-env ] || uv venv ~/vllm-env --python 3.12
VIRTUAL_ENV=~/vllm-env uv pip install vllm==0.11.0 transformers==4.57.3 "huggingface_hub[cli]"
~/vllm-env/bin/hf download "$MODEL_ID" --local-dir "$MODEL_DIR"

# Served under "EvoCUA-S2" because the agent sends --model as the request's model name.
# max_tokens defaults to 32768, so context must exceed that plus ~5 screenshots.
sudo tee /etc/systemd/system/vllm.service >/dev/null <<EOF
[Unit]
Description=vLLM serving $MODEL_ID
After=network-online.target

[Service]
User=$USER
ExecStart=$HOME/vllm-env/bin/vllm serve $MODEL_DIR \\
  --served-model-name EvoCUA-S2 EvoCUA \\
  --host 127.0.0.1 --port 8000 --tensor-parallel-size $TP \\
  --max-model-len 65536 --gpu-memory-utilization 0.90 \\
  --limit-mm-per-prompt '{"image": 8}'
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now vllm
echo "Waiting for vLLM to load..."
until curl -sf http://127.0.0.1:8000/v1/models >/dev/null; do sleep 10; done
curl -s http://127.0.0.1:8000/v1/models
