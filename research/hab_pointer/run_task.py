"""HAB's `run_benchmark.py` with the Bedrock gpt-5.4 judge installed: same arguments as run_benchmark.py.

    cd HealthAdminBench && PYTHONPATH=.:../research:../research/vendor .venv/bin/python ../research/hab_pointer/run_task.py \
        --agent-module hab_pointer.agent --agent pointer --model Qwen3.8-27B -p general -o screenshot_only \
        --tasks benchmark/v3/tasks/dme/fax-easy-1.json --url http://localhost:3002 --output RESULTS
"""
import os
import sys

HAB = os.environ.get("HAB_ROOT") or os.getcwd()
sys.path.insert(0, HAB)
os.chdir(HAB)

from hab_pointer import bedrock_judge  # noqa: E402

bedrock_judge.install()

import run_benchmark  # noqa: E402

if __name__ == "__main__":
    sys.argv = ["run_benchmark.py", *sys.argv[1:]]
    run_benchmark.main()
