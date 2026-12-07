#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
ACV_PYTHON="${ACV_PYTHON:-python3}"
"$ACV_PYTHON" -m unittest discover -s tests -v
for suite in main stress sensitivity depth_diagnostic adaptive_validation adaptive_stress; do
  "$ACV_PYTHON" -m acv.experiment --config "configs/$suite.json" --output "results/$suite" --workers "${ACV_WORKERS:-4}"
done
"$ACV_PYTHON" -m acv.workflow_benchmark
"$ACV_PYTHON" scripts/benchmark_planners.py
"$ACV_PYTHON" scripts/verify_results.py
"$ACV_PYTHON" scripts/analyze_results.py
"$ACV_PYTHON" scripts/analyze_adaptive.py
"$ACV_PYTHON" examples/student_workflow.py > results/student_workflow.json
"$ACV_PYTHON" examples/adaptive_workflow.py > results/adaptive_workflow.json
