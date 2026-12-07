#!/usr/bin/env bash
# Pulls the two third-party agents this code builds on into research/vendor/ at the
# exact commits I used. Both are Apache-2.0; their licenses come along with them.
#   vendor/pointer/  Pointer's OSWorld agent (prompts, tool schemas, plan types, VM helpers)
#   vendor/agents/   Tencent UI-Mate reference agent (used by the open-model baseline)
set -euo pipefail
cd "$(dirname "$0")"
POINTER=https://raw.githubusercontent.com/Pointer-so/OSWorld/1c4c9f23374dfcfa5f00a2f0941ba793571799ec
UIMATE=https://raw.githubusercontent.com/Tencent/UI-Mate/1cb9e1e44ce856e23b593992b02efbd489943fcb
mkdir -p vendor/pointer vendor/agents
for f in prompts.py types.py tools.py utils.py knowledge.py; do
  curl -fsSL "$POINTER/mm_agents/pointer/$f" -o "vendor/pointer/$f"
done
curl -fsSL "$POINTER/LICENSE" -o vendor/pointer/LICENSE
# upstream's __init__ imports every agent and wants API keys at import time, so skip it
echo '"""Pointer modules from Pointer-so/OSWorld (mm_agents/pointer), see fetch_vendor.sh."""' > vendor/pointer/__init__.py
for f in ui_mate_agent.py demo_workflow.py; do
  curl -fsSL "$UIMATE/agents/$f" -o "vendor/agents/$f"
done
curl -fsSL "$UIMATE/LICENSE" -o vendor/UI-Mate-LICENSE
: > vendor/agents/__init__.py   # upstream's version imports both modules eagerly

# only local change: import parallel lazily so tools.py loads without that package
# (web_search / web_fetch aren't used here)
patch -s -d vendor/pointer -p1 <<'PATCH'
--- a/tools.py
+++ b/tools.py
@@ -10,7 +10,6 @@
 from typing import Any, Callable
 
 import requests
-from parallel import Parallel
 
 from .utils import ToolResult, resize_and_encode_png
 
@@ -501,7 +500,9 @@
         pass
 
 
-def _get_parallel_client() -> Parallel:
+def _get_parallel_client():
+    from parallel import Parallel  # imported lazily, see fetch_vendor.sh
+
     return Parallel(api_key=os.environ["PARALLEL_API_KEY"])
 
 
PATCH
echo "vendor/ ready"
