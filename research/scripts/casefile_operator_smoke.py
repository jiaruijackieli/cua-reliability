"""Smoke test of the casefile operator on an open model: one operator_step from the vLLM endpoint on a toy page
(accessibility tree + screenshot), parsed exactly as the casefile arm parses it. Exit 0 = a usable answer.

    PYTHONPATH=HAB:research:research/vendor python research/scripts/casefile_operator_smoke.py --model Qwen3.8-27B \
        --base-url http://127.0.0.1:8000/v1 [--planner]

--planner also checks the planner route (PLANNER=open): one work-order draft in the shared planner layout on a toy
record, parsed with the nested shape check; it must submit the member ID it was given.
"""
import argparse
import io
import json
import sys

from pathlib import Path

from PIL import Image

# Run as scripts/casefile_operator_smoke.py, sys.path[0] is scripts/, where the runner scripts/hab_casefile.py
# would shadow the hab_casefile package
sys.path = [p for p in sys.path if Path(p or ".").resolve() != Path(__file__).resolve().parent]

from hab_casefile import prompts as P
from hab_casefile.llm import OpenModel, png_block, text_block

WORK_ORDER = {"deliverables": [{"id": "D1", "what": "Fill Member ID", "fields": {"Member ID": "ABC123456"},
                                "commit_control": "none", "done_when": "Member ID field shows ABC123456"}]}
PAGE = "textbox 'Member ID' [member-id] value=''\nbutton 'Submit Request' [submit]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--planner", action="store_true")
    args = ap.parse_args()
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), "white").save(buf, format="PNG")
    llm = OpenModel(args.model, args.base_url)
    blocks = [text_block(f"TASK:\nEnter the member ID.\n\nWORK ORDER:\n{json.dumps(WORK_ORDER)}"),
              text_block('LEDGER:\n[{"id": "D1", "status": "pending", "notes": ""}]\n\nRECENT ACTIONS: (none)\n\n'
                         "STEPS USED: 0 of 20."),
              text_block(f"CURRENT PAGE: http://localhost:3002/emr\nACCESSIBILITY TREE:\n{PAGE}"),
              png_block(buf.getvalue())]
    r = llm.respond("execute", P.EXECUTE_SYSTEM, blocks, "operator_step", "Ledger update and the next actions.",
                    P.EXECUTE_SCHEMA)
    print(json.dumps(r, indent=1))
    print(json.dumps(llm.totals(), indent=1))
    fills = [a for a in r.get("actions") or [] if isinstance(a, dict) and a.get("kind") == "fill"]
    ok = any(a.get("ref") == "member-id" and a.get("text") == "ABC123456" for a in fills)
    print("operator smoke", "OK" if ok else "FAILED: expected fill(member-id, ABC123456)")
    if ok and args.planner:
        ok = planner_smoke(args)
    return 0 if ok else 1


def planner_smoke(args) -> bool:
    evidence = ("=== SCREEN 1: http://localhost:3002/emr/referral/REF-1 ===\nStaticText 'Patient: Doe, Jane'\n"
                "StaticText 'Member ID: ABC123456'\nStaticText 'CPT 73721 MRI knee'\n"
                "textbox 'Member ID' [member-id] value=''\nbutton 'Submit Request' [submit]")
    llm = OpenModel(args.model, args.base_url, max_tokens=32768)
    tools = [{"name": "work_order", "description": "The complete work order.", "input_schema": P.WORK_ORDER_SCHEMA},
             {"name": "review", "description": "Issues fixed and the corrected work order.",
              "input_schema": P.REVIEW_SCHEMA}]
    blocks = [text_block("TASK:\nSubmit the authorization request for this referral with the member ID.\n\n"
                         "STEP BUDGET: 10 page steps remain.\n\nHARVEST LOG (already done in the portal, in order):\n"
                         f"(none)\n\nEVIDENCE (1 screens, page text):\n{evidence}"),
              text_block(f"YOUR ROLE: DECIDE\n{P.PLANNER_ROLE['decide']}\n\nWrite the work order (independent "
                         "draft 1).\n\nAnswer by calling the work_order tool.")]
    try:
        wo = llm.respond("decide", P.PLANNER_SYSTEM, blocks, "work_order", "The complete work order.",
                         P.WORK_ORDER_SCHEMA, tools=tools)
    except RuntimeError as e:
        print(f"planner smoke FAILED: {e}")
        return False
    print(json.dumps(llm.totals(), indent=1))
    ok = "ABC123456" in json.dumps(wo.get("deliverables"))
    print("planner smoke", "OK" if ok else "FAILED: the work order does not enter member ID ABC123456")
    return ok


if __name__ == "__main__":
    sys.exit(main())
