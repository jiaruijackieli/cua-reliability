"""Ledger tool definition and the closurefirst prompt, shared by the Claude and open-model agents."""

CLOSURE_TOOL_NAME = "closure_ledger"
NOOP_COMMAND = "pyautogui.sleep(0.1)\n"
PLANNER_RETRIES = 3
MAX_LEDGER_ONLY_TURNS = 3  # ledger-only replies answered in-process per environment step

CLOSURE_TOOL = {
    "name": CLOSURE_TOOL_NAME,
    "description": (
        "Constraint closure ledger for the plan given with the task. Ops: "
        "start_step(step_id[, force_reopen]) before working on a step; finish_step(step_id) when done; "
        "verify(constraint_id, passed, evidence) when the plan says to check a constraint; "
        "request_commit(step_id) before any irreversible step; "
        "add_step(description, affects, kind) for unplanned state-changing work; "
        "report_change(affects, description) if state changed outside a step; status. "
        "Returns the ledger's decision and the status of every constraint. "
        "Call it in the same turn as computer actions; it does not touch the screen."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": ["start_step", "finish_step", "verify", "request_commit",
                                               "add_step", "report_change", "status"]},
            "step_id": {"type": "string"},
            "constraint_id": {"type": "string"},
            "passed": {"type": "boolean", "description": "verify: whether the constraint holds on screen"},
            "evidence": {"type": "string", "description": "verify: what you saw, e.g. 'B10 shows $9,450'"},
            "description": {"type": "string"},
            "affects": {"type": "array", "items": {"type": "string"},
                        "description": "add_step/report_change: ids of constraints the change can affect"},
            "kind": {"type": "string", "enum": ["edit", "navigate", "read", "commit"]},
            "force_reopen": {"type": "boolean"},
        },
        "required": ["op"],
    },
}

CLOSURE_SYSTEM_PROMPT = """<CONSTRAINT_CLOSURE>
The task comes with a constraint closure plan. Principle: finish changing something, verify it, avoid changing it again, then commit. Never check, change, check, change.
* Track progress with the closure_ledger tool, in the same turn as your computer actions: start_step before working on a step, finish_step right after it is done. Follow the schedule order unless the screen forces otherwise.
* A constraint is CLOSED once no remaining step can change it; finish_step tells you when. Only then look at the screen and call verify with passed and concrete evidence. Verifying earlier is rejected because the result would go stale.
* Once a constraint is VERIFIED, avoid actions that could change it. If a change is truly necessary, start_step with force_reopen=true (or report_change if it already happened); the constraint REOPENS and must be re-verified when it closes again.
* Before an irreversible or finalizing action (send, submit, delete, purchase, upload, final save/export) call request_commit for that step and act only if APPROVED.
* State-changing work that is not in the plan: add_step (with the constraints it can affect) first, then start_step it.
* Do not finish (reply without tool calls) until every constraint is VERIFIED. If one FAILED, fix it or declare [INFEASIBLE].
</CONSTRAINT_CLOSURE>"""
