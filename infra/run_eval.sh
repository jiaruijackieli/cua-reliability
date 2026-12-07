#!/usr/bin/env bash
# Runs ON the GPU host. Launches OSWorld-Verified with the served EvoCUA model in a tmux session.
#   META=test_small NUM_ENVS=4 ./run_eval.sh      # 39-task smoke test
#   META=test_nogdrive NUM_ENVS=30 ./run_eval.sh  # 361 tasks (official, no Google Drive)
set -euo pipefail
META=${META:-test_small}
NUM_ENVS=${NUM_ENVS:-4}
RESULT_DIR=${RESULT_DIR:-./results/evocua-$(date +%m%d-%H%M)-$META}
cd ~/OSWorld
set -a; source .env; set +a

tmux new-session -d -s osworld "PYTHONPATH=. uv run python scripts/python/run_multienv_evocua.py \
  --headless --provider_name aws --region $AWS_REGION --observation_type screenshot \
  --model EvoCUA-S2 --prompt_style S2 --coordinate_type relative --resize_factor 32 \
  --max_history_turns 4 --temperature 0.01 --max_steps 50 \
  --password osworld-public-evaluation --client_password osworld-public-evaluation \
  --test_all_meta_path evaluation_examples/$META.json \
  --num_envs $NUM_ENVS --result_dir $RESULT_DIR 2>&1 | tee run-$META.log"
echo "Started in tmux session 'osworld' (tmux attach -t osworld). Results: ~/OSWorld/$RESULT_DIR"
