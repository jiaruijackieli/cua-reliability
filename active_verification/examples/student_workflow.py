"""Run the fully local, reproducible student reminder integration demo."""

from __future__ import annotations

import json
from pathlib import Path
import sys

# Allow exactly the documented command from a source checkout, without install.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from acv.workflow import (  # noqa: E402
    ACVReadScheduler,
    AmbiguousCommitError,
    ReminderIntent,
    SQLiteReminderStore,
    WorkflowController,
)


class ApproveExtensionBeforeCommit:
    """Fault injection: an independent source changes after verification."""

    def __init__(self, store):
        self.store = store

    def execute(self, intent):
        self.store.set_extension(intent, True)
        return self.store.execute(intent)

    def reconcile(self, intent):
        return self.store.reconcile(intent)


class LoseCommitResponse:
    """Fault injection: successful local commit, lost acknowledgement."""

    def __init__(self, store):
        self.store = store

    def execute(self, intent):
        result = self.store.execute(intent)
        if result.status == "committed":
            raise AmbiguousCommitError("injected acknowledgement loss after commit")
        return result

    def reconcile(self, intent):
        return self.store.reconcile(intent)


def run_demo() -> dict:
    assignment = "assignment-01"
    with SQLiteReminderStore() as store:
        fixtures = [
            ("eligible", {}),
            ("submitted", {"submitted": True}),
            ("extension", {"extension_approved": True}),
            ("contacted", {"already_contacted": True}),
            ("racing-extension", {}),
            ("lost-acknowledgement", {}),
        ]
        for student, flags in fixtures:
            store.seed_student(assignment, student, **flags)

        scheduler = ACVReadScheduler()
        controller = WorkflowController(store, store, scheduler)
        scenarios = []
        for student in ("eligible", "submitted", "extension", "contacted", "missing-student"):
            run = controller.run(ReminderIntent(assignment, student, request_id="first-attempt"))
            scenarios.append({"scenario": student, **run.to_dict()})

        race = WorkflowController(store, ApproveExtensionBeforeCommit(store), ACVReadScheduler())
        run = race.run(ReminderIntent(assignment, "racing-extension", "race-attempt"))
        scenarios.append({"scenario": "extension-approved-after-check", **run.to_dict()})

        ambiguous = WorkflowController(store, LoseCommitResponse(store), ACVReadScheduler())
        run = ambiguous.run(ReminderIntent(assignment, "lost-acknowledgement", "ambiguous-attempt"))
        scenarios.append({"scenario": "ambiguous-response-reconciled", **run.to_dict()})

        # Bypass advisory reads deliberately to exercise the commit boundary.
        retry = store.execute(ReminderIntent(assignment, "eligible", request_id="different-request-id"))
        return {
            "scope": "SQLite sandbox only; no real email or network access",
            "scheduler": "ACV expected-loss scheduling with illustrative source parameters",
            "scenarios": scenarios,
            "retry_with_different_request_id": {
                "status": retry.status,
                "reason": retry.reason,
                "outbox_id": retry.outbox_id,
            },
            "outbox_count": len(store.outbox()),
            "outbox": store.outbox(),
            "guarantee": "At most one local outbox row per assignment/student; eligibility checked at commit",
        }


if __name__ == "__main__":
    print(json.dumps(run_demo(), indent=2, sort_keys=True))
