#!/usr/bin/env bash
# Run on the dedicated g7e host after syncing OSWorld and research.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
trap 'sudo shutdown -c; sudo shutdown -h +15' ERR
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
# Fetch the two small checkpoints while installing the harness and serving stack.
uv tool run --from huggingface-hub hf download Qwen/Qwen3.5-9B --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a > "$HOME/download-qwen35.log" 2>&1 &
download1=$!
uv tool run --from huggingface-hub hf download tencent/UI-Mate-9B --revision 05dd5f2975195a5bb03d4363e8767f12158c8421 > "$HOME/download-uimate.log" 2>&1 &
download2=$!
sudo apt-get update -qq
sudo apt-get install -y -qq tmux libgl1 libglib2.0-0 tesseract-ocr ninja-build
cd "$HOME/OSWorld"
test -f mm_agents/surferH/agp_client/pyproject.toml
uv sync --frozen
[ -x "$HOME/baseline-serving/bin/python" ] || uv venv "$HOME/baseline-serving" --python 3.12
uv pip install --python "$HOME/baseline-serving/bin/python" 'vllm==0.32.0' 'transformers==5.19.0'
uv pip freeze --python "$HOME/baseline-serving/bin/python" > "$HOME/baseline-serving-versions.txt"
PYTHONPATH=.:"$HOME/research/vendor" .venv/bin/python -c 'from desktop_env.desktop_env import DesktopEnv; from agents.ui_mate_agent import UIMateAgent; print("Harness imports OK")'
wait "$download1"
wait "$download2"
exec "$HOME/research/scripts/run_baseline_models.sh"
