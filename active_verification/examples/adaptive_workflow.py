"""Exercise observation-conditioned checking against a real local database."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acv.workflow import ACVReadScheduler, ReminderIntent, SQLiteReminderStore, WorkflowController


def main():
    records = []
    with SQLiteReminderStore() as store:
        for student, submitted in (("eligible", False), ("already-submitted", True)):
            store.seed_student("example-assignment", student, submitted=submitted)
            controller = WorkflowController(store, store, ACVReadScheduler(planner="adaptive"))
            run = controller.run(ReminderIntent("example-assignment", student, "example-request"))
            records.append(run.to_dict())
        assert records[0]["result"]["status"] == "committed"
        assert records[1]["result"]["status"] == "deferred"
        assert sum(r["stage"] == "observe" for r in records[1]["audit"]) == 1
        outbox = [dict(row) for row in store.connection.execute("SELECT * FROM outbox")]
        assert len(outbox) == 1
    print(json.dumps({"scope": "Synthetic records in real local SQLite; no email sent.",
                      "planner": "adaptive", "runs": records, "outbox": outbox}, indent=2))


if __name__ == "__main__":
    main()
