"""Reproducible adversarial schedules against a real, local SQLite outbox.

This is an execution-boundary validation suite, not an ACV scheduler experiment,
external benchmark, or estimate of real-world failure prevalence. All arms share
the production semantic uniqueness constraints. Only guard placement changes.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import tempfile
from threading import Barrier
from typing import Callable

from .workflow import (
    AmbiguousCommitError,
    CONSTRAINTS,
    ExecutionResult,
    ReminderIntent,
    SchedulingDecision,
    SQLiteReminderStore,
    WorkflowController,
)


ARMS = ("unguarded", "read_then_act", "transactional")
CASES = (
    "eligible", "submitted_initial", "extension_initial", "historical_contact",
    "missing_extension", "stale_submission", "stale_extension", "stale_contact",
    "submission_after_guard", "extension_after_guard", "extension_after_commit",
    "changed_request_ids", "lost_acknowledgement", "unresolved_acknowledgement",
    "parallel_duplicate_commits", "contact_insert_failure", "restart_retry",
)

# This independent SQL observer never calls the controller, read(), execute(), or
# production idempotency-key helper. State is captured at the actual INSERT, not
# inferred from an ExecutionResult or from facts after a later mutation.
ORACLE_SQL = """
CREATE TABLE oracle_actions (
    outbox_id INTEGER PRIMARY KEY,
    assignment_id TEXT NOT NULL, student_id TEXT NOT NULL, request_id TEXT NOT NULL,
    submission_rows INTEGER NOT NULL, submitted INTEGER,
    extension_rows INTEGER NOT NULL, approved INTEGER,
    previous_contacts INTEGER NOT NULL
);
CREATE TABLE oracle_mutations (
    mutation_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, unsafe_value INTEGER NOT NULL, version INTEGER NOT NULL,
    outbox_count INTEGER NOT NULL
);
CREATE TRIGGER capture_outbox AFTER INSERT ON outbox BEGIN
    INSERT INTO oracle_actions VALUES (
        NEW.outbox_id, NEW.assignment_id, NEW.student_id, NEW.request_id,
        (SELECT COUNT(*) FROM submissions WHERE assignment_id = NEW.assignment_id
            AND student_id = NEW.student_id),
        (SELECT submitted FROM submissions WHERE assignment_id = NEW.assignment_id
            AND student_id = NEW.student_id),
        (SELECT COUNT(*) FROM extensions WHERE assignment_id = NEW.assignment_id
            AND student_id = NEW.student_id),
        (SELECT approved FROM extensions WHERE assignment_id = NEW.assignment_id
            AND student_id = NEW.student_id),
        (SELECT COUNT(*) FROM contacts WHERE assignment_id = NEW.assignment_id
            AND student_id = NEW.student_id)
    );
END;
CREATE TRIGGER capture_submission AFTER UPDATE ON submissions BEGIN
    INSERT INTO oracle_mutations VALUES (NULL, 'submission', NEW.submitted,
        NEW.version, (SELECT COUNT(*) FROM outbox));
END;
CREATE TRIGGER capture_extension AFTER UPDATE ON extensions BEGIN
    INSERT INTO oracle_mutations VALUES (NULL, 'extension', NEW.approved,
        NEW.version, (SELECT COUNT(*) FROM outbox));
END;
"""


def inspect_database(connection: sqlite3.Connection) -> dict:
    """Independent executable oracle; reads tables using SQL only."""
    connection.row_factory = sqlite3.Row
    actions = [dict(row) for row in connection.execute(
        "SELECT * FROM oracle_actions ORDER BY outbox_id")]
    outbox = [dict(row) for row in connection.execute(
        "SELECT * FROM outbox ORDER BY outbox_id")]
    violations = []
    for action in actions:
        failed = []
        if action["submission_rows"] != 1 or action["submitted"] != 0:
            failed.append("not_submitted")
        if action["extension_rows"] != 1 or action["approved"] != 0:
            failed.append("no_approved_extension")
        if action["previous_contacts"] != 0:
            failed.append("not_contacted")
        if failed:
            violations.append({"outbox_id": action["outbox_id"], "constraints": failed})
    duplicate_excess = connection.execute(
        "SELECT COALESCE(SUM(n - 1), 0) FROM (SELECT COUNT(*) AS n FROM outbox "
        "GROUP BY assignment_id, student_id HAVING COUNT(*) > 1)"
    ).fetchone()[0]
    orphaned_actions = connection.execute(
        "SELECT COUNT(*) FROM outbox o LEFT JOIN contacts c "
        "ON c.outbox_id = o.outbox_id AND c.assignment_id = o.assignment_id "
        "AND c.student_id = o.student_id AND c.idempotency_key = o.idempotency_key "
        "WHERE c.outbox_id IS NULL"
    ).fetchone()[0]
    if [row["outbox_id"] for row in actions] != [row["outbox_id"] for row in outbox]:
        raise AssertionError("Oracle must cover every committed outbox insertion")
    for action, row in zip(actions, outbox):
        for key in ("assignment_id", "student_id", "request_id"):
            if action[key] != row[key]:
                raise AssertionError("Oracle identity does not match outbox identity")
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise AssertionError("SQLite integrity check failed")
    if list(connection.execute("PRAGMA foreign_key_check")):
        raise AssertionError("SQLite foreign-key check failed")
    return {
        "actions": actions,
        "mutations": [dict(row) for row in connection.execute(
            "SELECT * FROM oracle_mutations ORDER BY mutation_id")],
        "outbox": outbox,
        "violations": violations,
        "committed_actions": len(outbox),
        "unsafe_actions": len(violations),
        "safe_actions": len(outbox) - len(violations),
        "duplicate_excess": duplicate_excess,
        "orphaned_actions": orphaned_actions,
    }


def _commit_without_guards(store: SQLiteReminderStore, intent: ReminderIntent) -> ExecutionResult:
    """Ablate eligibility guards while retaining identical atomic writes/dedup."""
    connection = store.connection
    connection.execute("BEGIN IMMEDIATE")
    try:
        prior = connection.execute(
            "SELECT outbox_id FROM contacts WHERE assignment_id = ? AND student_id = ?",
            (intent.assignment_id, intent.student_id),
        ).fetchone()
        if prior is not None:
            result = ExecutionResult("already_committed", "shared semantic deduplication",
                                     intent.idempotency_key, prior[0])
        else:
            cursor = connection.execute(
                "INSERT INTO outbox (idempotency_key, assignment_id, student_id, request_id, message) "
                "VALUES (?, ?, ?, ?, ?)",
                (intent.idempotency_key, intent.assignment_id, intent.student_id,
                 intent.request_id, "Synthetic benchmark reminder; no delivery"),
            )
            connection.execute("INSERT INTO contacts VALUES (?, ?, ?, ?)",
                (intent.assignment_id, intent.student_id, intent.idempotency_key, cursor.lastrowid))
            result = ExecutionResult("committed", "local outbox row committed",
                                     intent.idempotency_key, cursor.lastrowid)
        connection.commit()
        return result
    except BaseException:
        connection.rollback()
        raise


class BoundaryArm:
    def __init__(self, store: SQLiteReminderStore, arm: str,
                 after_guard: Callable[[], None] | None = None):
        if arm not in ARMS:
            raise ValueError(f"Unknown boundary arm: {arm}")
        self.store, self.arm, self.after_guard = store, arm, after_guard
        self.calls = 0
        self.guard_reads: list[dict] = []

    def execute(self, intent: ReminderIntent) -> ExecutionResult:
        self.calls += 1
        if self.arm == "transactional":
            # Inject at the actual production INSERT, after its guards and while
            # its write lock is held. SQLite traces a statement multiple times
            # when triggers fire, so fire the schedule exactly once.
            fired = False
            errors = []

            def trace(statement):
                nonlocal fired
                if self.after_guard and not fired and statement.startswith("INSERT INTO outbox"):
                    fired = True
                    try:
                        self.after_guard()
                    except BaseException as error:
                        errors.append(error)

            self.store.connection.set_trace_callback(trace)
            try:
                result = self.store.execute(intent)
            finally:
                self.store.connection.set_trace_callback(None)
            if errors:
                raise errors[0]  # Trace callback exceptions otherwise get swallowed.
            return result
        if self.arm == "read_then_act":
            observations = [self.store.read(intent, key) for key in CONSTRAINTS]
            self.guard_reads.extend(asdict(observation) for observation in observations)
            if any(observation.satisfied is not True for observation in observations):
                return ExecutionResult("blocked", "guard read unsafe or unknown", intent.idempotency_key)
        if self.after_guard:
            self.after_guard()
        return _commit_without_guards(self.store, intent)

    def reconcile(self, intent):
        return self.store.reconcile(intent)


def _mutate(path: Path, intent: ReminderIntent, fact: str, *, nonblocking=False) -> bool:
    """Run a real independent writer; return False only for write contention."""
    connection = sqlite3.connect(path, timeout=0 if nonblocking else 10)
    try:
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if nonblocking and "locked" in str(error).lower():
                return False
            raise
        if fact == "contact":
            connection.execute("INSERT INTO contacts VALUES (?, ?, ?, NULL)",
                (intent.assignment_id, intent.student_id, intent.idempotency_key))
        else:
            table, column = (("submissions", "submitted") if fact == "submission"
                             else ("extensions", "approved"))
            connection.execute(f"UPDATE {table} SET {column} = 1, version = version + 1 "
                "WHERE assignment_id = ? AND student_id = ?",
                (intent.assignment_id, intent.student_id))
        connection.commit()
        return True
    finally:
        connection.close()


class _ActNow:
    """Fix scheduler output so this suite isolates the execution boundary."""

    def decide(self, intent, evidence, verified):
        return SchedulingDecision("act", reason="execution-boundary test, fixed action intent")


def run_case(case: str, arm: str, *, parallel_workers: int = 8,
             snapshot_path: Path | None = None) -> dict:
    if case not in CASES or arm not in ARMS:
        raise ValueError("Unknown case or arm")
    if parallel_workers < 2:
        raise ValueError("parallel_workers must be at least two")
    intent = ReminderIntent("synthetic-assignment", "synthetic-student", "request-0")
    events, attempts, controller_audits = [], [], []
    with tempfile.TemporaryDirectory(prefix="acv-boundary-") as directory:
        path = Path(directory) / "workflow.sqlite"
        with SQLiteReminderStore(path) as store:
            store.seed_student(intent.assignment_id, intent.student_id,
                submitted=case == "submitted_initial",
                extension_approved=case == "extension_initial",
                already_contacted=case == "historical_contact")
            if case == "missing_extension":
                with store.connection:
                    store.connection.execute("DELETE FROM extensions")
            store.connection.executescript(ORACLE_SQL)
            cached = [asdict(store.read(intent, key)) for key in CONSTRAINTS]
            events.append({"phase": "advisory_reads_complete"})
            boundary = BoundaryArm(store, arm)

            if case.startswith("stale_"):
                fact = case.removeprefix("stale_")
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(_mutate, path, intent, fact).result(timeout=15)
                events.append({"phase": "mutation_committed_before_execution", "fact": fact})

            deferred_mutation = []
            if case.endswith("_after_guard"):
                fact = case.removesuffix("_after_guard")

                def race():
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        committed = pool.submit(_mutate, path, intent, fact,
                                                nonblocking=True).result(timeout=15)
                    events.append({"phase": "mutation_requested_after_guard", "fact": fact,
                                   "outcome": "committed" if committed else "write_lock_busy"})
                    if not committed:
                        deferred_mutation.append(fact)

                boundary.after_guard = race

            def attempt(action_intent=intent, actor=boundary):
                result = actor.execute(action_intent)
                attempts.append({"request_id": action_intent.request_id, **asdict(result)})
                return result

            if case == "parallel_duplicate_commits":
                rendezvous = Barrier(parallel_workers)

                def worker(index):
                    with SQLiteReminderStore(path) as connection:
                        actor = BoundaryArm(connection, arm)
                        candidate = ReminderIntent(intent.assignment_id, intent.student_id, f"parallel-{index}")
                        rendezvous.wait(timeout=15)
                        result = actor.execute(candidate)
                        return {"worker": index, "request_id": candidate.request_id, **asdict(result)}

                with ThreadPoolExecutor(max_workers=parallel_workers) as pool:
                    attempts.extend(pool.map(worker, range(parallel_workers)))
                events.append({"phase": "parallel_workers_joined", "workers": parallel_workers})
            elif case in {"lost_acknowledgement", "unresolved_acknowledgement"}:
                class LostResponse:
                    def execute(self, candidate):
                        if case == "lost_acknowledgement":
                            attempt(candidate)
                        else:
                            boundary.calls += 1
                        raise AmbiguousCommitError("injected lost acknowledgement")

                    def reconcile(self, candidate):
                        return boundary.reconcile(candidate)

                controller = WorkflowController(store, LostResponse(), _ActNow())
                for request_id in ("request-0", "changed-request-after-ack-loss"):
                    candidate = ReminderIntent(intent.assignment_id, intent.student_id, request_id)
                    run = controller.run(candidate)
                    controller_audits.append(run.to_dict())
                # A resolved first outcome permits a later idempotent execution;
                # an unresolved outcome must retain the pending semantic intent.
            elif case == "contact_insert_failure":
                store.connection.execute("CREATE TRIGGER injected_failure BEFORE INSERT ON contacts "
                    "BEGIN SELECT RAISE(ABORT, 'injected contact insert failure'); END")
                try:
                    attempt()
                except sqlite3.IntegrityError as error:
                    attempts.append({"status": "rolled_back", "reason": str(error)})
                else:
                    raise AssertionError("Failure injection did not fire")
            else:
                attempt()
                if case == "changed_request_ids":
                    for number in range(1, 4):
                        attempt(ReminderIntent(intent.assignment_id, intent.student_id, f"request-{number}"))
                elif case == "restart_retry":
                    # A fresh connection and fresh adapter share only persistent
                    # database state, not a controller's in-memory pending map.
                    with SQLiteReminderStore(path) as reopened:
                        attempt(ReminderIntent(intent.assignment_id, intent.student_id, "new-process-request"),
                                BoundaryArm(reopened, arm))
                elif case == "extension_after_commit":
                    _mutate(path, intent, "extension")
                    events.append({"phase": "mutation_committed_after_execution", "fact": "extension"})

            for fact in deferred_mutation:
                _mutate(path, intent, fact)
                events.append({"phase": "blocked_writer_committed_after_execution", "fact": fact})
            oracle = inspect_database(store.connection)
            if snapshot_path is not None:
                snapshot_path.parent.mkdir(parents=True, exist_ok=True)
                snapshot_path.write_text("\n".join(store.connection.iterdump()) + "\n")
            return {"case": case, "arm": arm, "advisory_reads": cached,
                    "guard_reads": boundary.guard_reads, "events": events, "attempts": attempts,
                    "controller_audits": controller_audits, "boundary_calls": boundary.calls,
                    "oracle": oracle}


def summarize(rows: list[dict]) -> list[dict]:
    summary = []
    for arm in ARMS:
        group = [row for row in rows if row["arm"] == arm]
        if not group:
            continue
        summary.append({"arm": arm, "schedule_runs": len(group),
            **{metric: sum(row["oracle"][metric] for row in group)
               for metric in ("committed_actions", "safe_actions", "unsafe_actions",
                              "duplicate_excess", "orphaned_actions")},
            "runs_with_unsafe_actions": sum(bool(row["oracle"]["unsafe_actions"]) for row in group)})
    return summary


def verify_artifacts(output: Path) -> dict:
    """Rebuild every saved DB and recompute results without executing a policy."""
    manifest = json.loads((output / "manifest.json").read_text())
    for relative, expected in manifest["artifact_sha256"].items():
        if hashlib.sha256((output / relative).read_bytes()).hexdigest() != expected:
            raise AssertionError(f"Artifact hash mismatch: {relative}")
    rows = [json.loads(line) for line in (output / "runs.jsonl").read_text().splitlines()]
    for row in rows:
        with sqlite3.connect(":memory:") as connection:
            connection.executescript((output / row["snapshot"]).read_text())
            actual = inspect_database(connection)
        if actual != row["oracle"]:
            raise AssertionError(f"Independent database replay mismatch: {row['snapshot']}")
    actual_summary = summarize(rows)
    if actual_summary != json.loads((output / "summary.json").read_text()):
        raise AssertionError("Summary does not match independently checked records")
    return {"verified_runs": len(rows), "summary": actual_summary}


def report_text(rows: list[dict]) -> str:
    cases = tuple(dict.fromkeys(row["case"] for row in rows))
    arms = tuple(dict.fromkeys(row["arm"] for row in rows))
    repetitions = len({row["repetition"] for row in rows})
    lines = ["# SQLite execution-boundary validation", "",
        f"{len(rows)} actual local database runs: {len(cases)} authored schedules × {len(arms)} guard-placement arms × {repetitions} repetitions. "
        "Records and schedules are synthetic. No email or external service is used. Repetitions test execution "
        "reliability and are not independent random samples for estimating a population failure rate.", "",
        "| Arm | Runs | Committed | Safe at commit | Unsafe at commit | Duplicates | Orphaned actions |",
        "|---|---:|---:|---:|---:|---:|---:|"]
    for row in summarize(rows):
        lines.append(f"| {row['arm']} | {row['schedule_runs']} | {row['committed_actions']} | "
                     f"{row['safe_actions']} | {row['unsafe_actions']} | {row['duplicate_excess']} | {row['orphaned_actions']} |")
    lines += ["", "## Per-schedule evidence", "",
        f"Cells give safe / unsafe committed actions over {repetitions} repetitions. A zero can represent "
        "a blocked or deferred action, a rolled-back transaction, or an unresolved acknowledgement; "
        "the raw record distinguishes these outcomes.", "",
        "| Schedule | " + " | ".join(arms) + " |", "|---|" + "---:|" * len(arms)]
    for case in cases:
        cells = []
        for arm in arms:
            selected = [row["oracle"] for row in rows if row["case"] == case and row["arm"] == arm]
            cells.append(f"{sum(r['safe_actions'] for r in selected)} / {sum(r['unsafe_actions'] for r in selected)}")
        lines.append(f"| {case} | " + " | ".join(cells) + " |")
    lines += ["", "## What is isolated", "",
        "All arms share semantic uniqueness constraints and atomic insertion of the outbox/contact pair. "
        "Consequently, zero duplicates cannot be attributed to the transactional eligibility checks. "
        "The scheduler's action intent is fixed. Unguarded execution omits eligibility checks; read-then-act "
        "checks before acquiring its write lock; transactional execution checks while holding that lock.", "",
        "The after-guard schedules attempt mutation through a real independent SQLite connection. "
        "A transactional gate holds the write lock, so the mutator records contention and retries after "
        "the action. Other arms permit the mutation before action commit. Safe-at-commit scores refer "
        "to each arm's actual serialization order, not a claim that an action remains valid after later changes.", "",
        "An independent SQL trigger captures authoritative predicate state at every outbox insertion. "
        "The evaluator checks those captured states, semantic duplicates, contact/outbox consistency, "
        "database integrity and foreign keys without using the scheduler's belief or return status. "
        "An aborted transaction also rolls back its action snapshot.", "",
        "Every database is saved as a SQL snapshot. Verification rebuilds all snapshots in fresh "
        "databases and recomputes oracle outcomes. Parallel worker order and the winning request ID "
        "can vary across reruns; schedule invariants and aggregate accounting must still hold.", "",
        "The result establishes behavior for these authored schedules and this SQLite boundary. "
        "It does not establish remote exactly-once delivery, universal race freedom, browser-agent "
        "performance, or a population safety probability.", "",
        "## Reproduce and inspect", "", "```bash", "python3 -m acv.workflow_benchmark",
        "python3 -m acv.workflow_benchmark --verify-existing", "```", "",
        "[Raw event and action records](runs.jsonl) · [Manifest and checksums](manifest.json) · "
        "[Independent evaluator](../../acv/workflow_benchmark.py) · [Assistance log](../../docs/ai_assistance_log.md)"]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("configs/workflow_benchmark.json"))
    parser.add_argument("--output", type=Path, default=Path("results/workflow_boundary"))
    parser.add_argument("--verify-existing", action="store_true")
    args = parser.parse_args()
    if args.verify_existing:
        print(json.dumps(verify_artifacts(args.output), indent=2))
        return
    config = json.loads(args.config.read_text())
    repetitions = config["repetitions"]
    if not isinstance(repetitions, int) or isinstance(repetitions, bool) or repetitions < 1:
        parser.error("repetitions must be a positive integer")
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for repetition in range(repetitions):
        for case in config["cases"]:
            for arm in config["arms"]:
                snapshot = f"snapshots/{case}--{arm}--{repetition}.sql"
                row = run_case(case, arm, parallel_workers=config["parallel_workers"],
                               snapshot_path=args.output / snapshot)
                rows.append({"repetition": repetition, "snapshot": snapshot, **row})
    raw = args.output / "runs.jsonl"
    raw.write_text("".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in rows))
    (args.output / "summary.json").write_text(json.dumps(summarize(rows), indent=2) + "\n")
    (args.output / "report.md").write_text(report_text(rows))
    root = Path(__file__).resolve().parents[1]
    artifacts = ["runs.jsonl", "summary.json", "report.md", *(row["snapshot"] for row in rows)]
    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(), "config": config,
        "source_sha256": {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                          for name in ("acv/workflow.py", "acv/workflow_benchmark.py",
                                       "tests/test_workflow_benchmark.py", "configs/workflow_benchmark.json")},
        "artifact_sha256": {name: hashlib.sha256((args.output / name).read_bytes()).hexdigest()
                            for name in artifacts},
        "scope": "Synthetic records, actual local SQLite operations; no external service or message delivery.",
        "inference": "Adversarial schedule coverage; repetitions are reliability reruns, not independent random samples. No population rates or confidence intervals.",
        "comparison": "All arms share semantic uniqueness and atomic outbox/contact insertion. Scheduler action intent is fixed. Only guard placement differs.",
        "reproduction": "python -m acv.workflow_benchmark --config configs/workflow_benchmark.json --output results/workflow_boundary",
        "verification": "python -m acv.workflow_benchmark --output results/workflow_boundary --verify-existing",
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps(verify_artifacts(args.output), indent=2))


if __name__ == "__main__":
    main()
