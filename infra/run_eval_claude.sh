#!/usr/bin/env bash
# Runs ON the CPU runner. Launches OSWorld-Verified with Claude on Bedrock in a tmux session.
#   ./run_eval_claude.sh                                   # 39-task smoke test, 4 envs
#   TASKS=id1,id2 ./run_eval_claude.sh                     # just these task ids
#   META=test_nogdrive NUM_ENVS=20 ./run_eval_claude.sh    # 361 tasks (official, no Google Drive)
#   CLOSURE=1 ./run_eval_claude.sh                         # Constraint Closure agent (= POLICY=closurefirst)
#   POLICY=none ./run_eval_claude.sh                       # plain AnthropicAgent (POLICY: none|closurefirst)
#   POLICY=closurefirst EXTRA="--no_closure_reopen" ./run_eval_claude.sh   # ablation
set -euo pipefail
META=${META:-test_small}
NUM_ENVS=${NUM_ENVS:-4}
MODEL=${MODEL:-claude-haiku-4-5}
MAX_STEPS=${MAX_STEPS:-50}
CLOSURE=${CLOSURE:-0}
POLICY=${POLICY:-}
[ "$CLOSURE" = 1 ] && [ -z "$POLICY" ] && POLICY=closurefirst
EXTRA=${EXTRA:-}
[ -n "$POLICY" ] && [ "$POLICY" != none ] && VARIANT=-$POLICY || VARIANT=
RESULT_DIR=${RESULT_DIR:-./results/$MODEL$VARIANT-$(date +%m%d-%H%M)-$META}
cd ~/OSWorld
export PATH=$HOME/.local/bin:$PATH
set -a; source .env; set +a

# Haiku 4.5 rejects adaptive thinking, so use a fixed thinking budget
tmux new-session -d -s osworld "PYTHONPATH=.:$HOME/research uv run python scripts/python/run_multienv_claude.py \
  --headless --provider_name aws --region $AWS_REGION --observation_type screenshot \
  --api_provider bedrock --model $MODEL --thinking regular --max_steps $MAX_STEPS ${POLICY:+--verification_policy $POLICY} $EXTRA \
  --client_password osworld-public-evaluation \
  --test_all_meta_path evaluation_examples/$META.json ${TASKS:+--specific_task_id $TASKS} \
  --num_envs $NUM_ENVS --result_dir $RESULT_DIR 2>&1 | tee run-$META.log"
echo "Started in tmux session 'osworld' (tmux attach -t osworld). Results: ~/OSWorld/$RESULT_DIR"
if [ -n "$VARIANT" ]; then echo "Closure metrics: uv run python ~/research/scripts/closure_report.py $RESULT_DIR"; fi
