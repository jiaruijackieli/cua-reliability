"""Local reminder integration with an independently enforced commit boundary.

This module never sends email. Its only effect is a row in a SQLite outbox.
Verification schedules are advisory; the transaction provides the local safety
guarantee. Independent GUI applications generally do not provide this boundary.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from typing import Mapping, Protocol


class Constraint(str, Enum):
    NOT_SUBMITTED = "not_submitted"
    NO_APPROVED_EXTENSION = "no_approved_extension"
    NOT_CONTACTED = "not_contacted"


CONSTRAINTS = tuple(Constraint)


@dataclass(frozen=True)
class ReminderIntent:
    assignment_id: str
    student_id: str
    request_id: str = ""

    def __post_init__(self) -> None:
        if (
            not isinstance(self.assignment_id, str)
            or not isinstance(self.student_id, str)
            or not self.assignment_id
            or not self.student_id
        ):
            raise ValueError("Assignment and student identifiers must be nonempty")
        if not isinstance(self.request_id, str):
            raise ValueError("Request identifier must be a string")

    @property
    def idempotency_key(self) -> str:
        # Request IDs are deliberately excluded: retries with a different
        # caller-generated ID still represent the same student reminder.
        identity = json.dumps(
            ["student-reminder-v1", self.assignment_id, self.student_id],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Evidence:
    constraint: Constraint
    satisfied: bool | None
    source: str
    version: int | None
    observation_number: int
    reason: str = ""


@dataclass(frozen=True)
class ExecutionResult:
    status: str
    reason: str
    idempotency_key: str
    outbox_id: int | None = None


class AmbiguousCommitError(RuntimeError):
    """The caller cannot infer whether an action committed from its response."""


class EvidenceSource(Protocol):
    def read(self, intent: ReminderIntent, constraint: Constraint) -> Evidence: ...


class ExecutionBoundary(Protocol):
    def execute(self, intent: ReminderIntent) -> ExecutionResult: ...

    def reconcile(self, intent: ReminderIntent) -> ExecutionResult: ...


@dataclass(frozen=True)
class SchedulingDecision:
    kind: str
    constraints: tuple[Constraint, ...] = ()
    reason: str = ""


class ReadScheduler(Protocol):
    def decide(
        self,
        intent: ReminderIntent,
        evidence: Mapping[Constraint, Evidence],
        verified: frozenset[Constraint],
    ) -> SchedulingDecision: ...


class VerifyAllScheduler:
    """Reference integration policy: refresh each independent source once."""

    def decide(self, intent, evidence, verified):
        remaining = tuple(key for key in CONSTRAINTS if key not in verified)
        if remaining:
            return SchedulingDecision("verify", remaining, "refresh every source")
        if any(evidence[key].satisfied is not True for key in CONSTRAINTS):
            return SchedulingDecision("defer", reason="unsafe or unknown evidence")
        return SchedulingDecision("act", reason="all evidence presently supports action")


class ACVReadScheduler:
    """Bridge the probabilistic core to an actual evidence-source protocol.

    Time is an explicit logical decision clock, not wall-clock time. Production
    adapters must supply elapsed-time semantics and calibrated source models.
    Parameters here are illustrative and are not empirical student statistics.
    """

    def __init__(self, *, defer_cost: float = 15.0, planner: str = "bundle") -> None:
        from acv import ConstraintSpec

        if planner not in ("bundle", "adaptive"):
            raise ValueError("planner must be 'bundle' or 'adaptive'")
        self.planner = planner
        self.specs = [
            ConstraintSpec(
                key=key.value,
                source=key.value,
                violation_cost=100.0,
                prior_unsafe=0.2,
                stationary_unsafe=0.2,
                drift_rate=0.002,
                observation_error=0.01,
                query_cost=0.1,
                query_latency=0,
            )
            for key in CONSTRAINTS
        ]
        self.defer_cost = defer_cost
        self.now = 0.0
        self._ledgers = {}
        self._seen: dict[str, dict[Constraint, int]] = {}

    def advance_time(self, amount: float) -> None:
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("Logical time increment must be finite and nonnegative")
        self.now += amount

    def decide(self, intent, evidence, verified):
        from acv import EvidenceLedger, choose_acv, choose_adaptive

        self.advance_time(1)
        identity = intent.idempotency_key
        if identity not in self._ledgers:
            self._ledgers[identity] = EvidenceLedger(self.specs)
            self._seen[identity] = {}
        ledger = self._ledgers[identity]
        seen = self._seen[identity]
        for key, observation in evidence.items():
            if observation.satisfied is None:
                if key in verified:
                    return SchedulingDecision("defer", reason=f"unknown evidence: {key.value}")
                # An unknown cached read may recover during a later attempt.
                return SchedulingDecision("verify", (key,), "refresh previously unknown evidence")
            if seen.get(key) != observation.observation_number:
                ledger.observe(
                    key.value,
                    observed_unsafe=not observation.satisfied,
                    now=self.now,
                    provenance=f"{observation.source}:v{observation.version}",
                )
                seen[key] = observation.observation_number
        solver = choose_adaptive if self.planner == "adaptive" else choose_acv
        options = {} if self.planner == "adaptive" else {"max_bundle_size": 3}
        decision = solver(
            self.specs,
            ledger,
            self.now,
            defer_cost=self.defer_cost,
            action_latency=0,
            excluded=tuple(key.value for key in verified),
            **options,
        )
        return SchedulingDecision(
            decision.kind,
            tuple(Constraint(key) for key in decision.keys),
            decision.reason,
        )


@dataclass
class WorkflowRun:
    intent: ReminderIntent
    result: ExecutionResult
    audit: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "intent": {**asdict(self.intent), "idempotency_key": self.intent.idempotency_key},
            "result": asdict(self.result),
            "audit": self.audit,
        }


class WorkflowController:
    """Schedule source reads, then cross a distinct action boundary.

    An ambiguous response is reconciled and never blindly retried. An adapter
    unable to establish the outcome must return an unresolved result.
    """

    def __init__(
        self,
        source: EvidenceSource,
        boundary: ExecutionBoundary,
        scheduler: ReadScheduler | None = None,
    ) -> None:
        self.source = source
        self.boundary = boundary
        self.scheduler = scheduler or VerifyAllScheduler()
        self.cache: dict[str, dict[Constraint, Evidence]] = {}
        # Retain the original immutable intent until an authoritative outcome
        # is established. This is process-local; production needs a durable
        # pending-action journal or downstream semantic idempotency as well.
        self._pending: dict[str, ReminderIntent] = {}

    def _settle_pending(self, intent: ReminderIntent, result: ExecutionResult) -> None:
        if result.status in {"committed", "already_committed", "reconciled", "blocked"}:
            self._pending.pop(intent.idempotency_key, None)

    def _reconcile_pending(self, intent: ReminderIntent, audit: list[dict]) -> ExecutionResult:
        try:
            result = self.boundary.reconcile(intent)
        except AmbiguousCommitError as error:
            result = ExecutionResult("unresolved", str(error), intent.idempotency_key)
        # Unexpected reconciliation errors propagate while retaining pending
        # state, so a caller's subsequent run still cannot repeat execution.
        audit.append({"stage": "reconcile", **asdict(result)})
        self._settle_pending(intent, result)
        return result

    def run(self, intent: ReminderIntent) -> WorkflowRun:
        if intent.idempotency_key in self._pending:
            audit: list[dict] = []
            pending_intent = self._pending[intent.idempotency_key]
            result = self._reconcile_pending(pending_intent, audit)
            return WorkflowRun(intent, result, audit)
        evidence = self.cache.setdefault(intent.idempotency_key, {})
        verified: set[Constraint] = set()
        audit = []
        # At most three independent refreshes. Reject invalid scheduler loops
        # explicitly rather than allowing unbounded verification.
        for _ in range(len(CONSTRAINTS) + 1):
            decision = self.scheduler.decide(intent, evidence, frozenset(verified))
            audit.append({"stage": "schedule", **asdict(decision)})
            if decision.kind == "verify":
                if (
                    not decision.constraints
                    or len(set(decision.constraints)) != len(decision.constraints)
                    or any(key not in CONSTRAINTS or key in verified for key in decision.constraints)
                ):
                    raise ValueError("Scheduler must select distinct, unread constraints")
                for key in decision.constraints:
                    observation = self.source.read(intent, key)
                    if observation.constraint != key:
                        raise ValueError("Evidence source returned the wrong constraint")
                    evidence[key] = observation
                    verified.add(key)
                    audit.append({"stage": "observe", **asdict(observation)})
                continue
            if decision.kind == "defer":
                result = ExecutionResult("deferred", decision.reason, intent.idempotency_key)
            elif decision.kind == "act":
                self._pending[intent.idempotency_key] = intent
                try:
                    result = self.boundary.execute(intent)
                    audit.append({"stage": "execute", **asdict(result)})
                    self._settle_pending(intent, result)
                except AmbiguousCommitError as error:
                    audit.append({"stage": "execute", "status": "ambiguous", "reason": str(error)})
                    result = self._reconcile_pending(intent, audit)
            else:
                raise ValueError(f"Unknown scheduler decision: {decision.kind}")
            return WorkflowRun(intent, result, audit)
        raise RuntimeError("Verification scheduler did not terminate")


class SQLiteReminderStore:
    """A closed-world, transactional sandbox; no network or delivery behavior."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.connection = sqlite3.connect(str(path), timeout=10)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._observation_number = 0
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS assignments (
                assignment_id TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS students (
                student_id TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS submissions (
                assignment_id TEXT REFERENCES assignments(assignment_id),
                student_id TEXT REFERENCES students(student_id),
                submitted INTEGER NOT NULL CHECK (submitted IN (0, 1)),
                version INTEGER NOT NULL,
                PRIMARY KEY (assignment_id, student_id)
            );
            CREATE TABLE IF NOT EXISTS extensions (
                assignment_id TEXT REFERENCES assignments(assignment_id),
                student_id TEXT REFERENCES students(student_id),
                approved INTEGER NOT NULL CHECK (approved IN (0, 1)),
                version INTEGER NOT NULL,
                PRIMARY KEY (assignment_id, student_id)
            );
            CREATE TABLE IF NOT EXISTS outbox (
                outbox_id INTEGER PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                assignment_id TEXT NOT NULL REFERENCES assignments(assignment_id),
                student_id TEXT NOT NULL REFERENCES students(student_id),
                request_id TEXT NOT NULL,
                message TEXT NOT NULL,
                UNIQUE (assignment_id, student_id)
            );
            CREATE TABLE IF NOT EXISTS contacts (
                assignment_id TEXT REFERENCES assignments(assignment_id),
                student_id TEXT REFERENCES students(student_id),
                idempotency_key TEXT NOT NULL UNIQUE,
                outbox_id INTEGER UNIQUE REFERENCES outbox(outbox_id),
                PRIMARY KEY (assignment_id, student_id)
            );
            """
        )

    def close(self) -> None:
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def seed_student(
        self,
        assignment_id: str,
        student_id: str,
        *,
        submitted: bool = False,
        extension_approved: bool = False,
        already_contacted: bool = False,
    ) -> None:
        intent = ReminderIntent(assignment_id, student_id)
        with self.connection:
            self.connection.execute("INSERT OR IGNORE INTO assignments VALUES (?)", (assignment_id,))
            self.connection.execute("INSERT OR IGNORE INTO students VALUES (?)", (student_id,))
            self.connection.execute(
                "INSERT INTO submissions VALUES (?, ?, ?, 1)",
                (assignment_id, student_id, int(submitted)),
            )
            self.connection.execute(
                "INSERT INTO extensions VALUES (?, ?, ?, 1)",
                (assignment_id, student_id, int(extension_approved)),
            )
            if already_contacted:
                self.connection.execute(
                    "INSERT INTO contacts VALUES (?, ?, ?, NULL)",
                    (assignment_id, student_id, intent.idempotency_key),
                )

    def set_extension(self, intent: ReminderIntent, approved: bool) -> None:
        self._update_fact("extensions", "approved", intent, approved)

    def set_submission(self, intent: ReminderIntent, submitted: bool) -> None:
        self._update_fact("submissions", "submitted", intent, submitted)

    def _update_fact(self, table, column, intent, value):
        with self.connection:
            cursor = self.connection.execute(
                f"UPDATE {table} SET {column} = ?, version = version + 1 "
                "WHERE assignment_id = ? AND student_id = ?",
                (int(value), intent.assignment_id, intent.student_id),
            )
            if cursor.rowcount != 1:
                raise KeyError("Cannot update a missing evidence record")

    def _known_identity(self, intent: ReminderIntent) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM assignments, students WHERE assignment_id = ? AND student_id = ?",
            (intent.assignment_id, intent.student_id),
        ).fetchone()
        return row is not None

    def read(self, intent: ReminderIntent, constraint: Constraint) -> Evidence:
        constraint = Constraint(constraint)
        self._observation_number += 1
        sources = {
            Constraint.NOT_SUBMITTED: "submissions",
            Constraint.NO_APPROVED_EXTENSION: "extensions",
            Constraint.NOT_CONTACTED: "contacts",
        }
        source = sources[constraint]
        args = (intent.assignment_id, intent.student_id)
        if not self._known_identity(intent):
            return Evidence(constraint, None, source, None, self._observation_number, "unknown identity")
        if constraint == Constraint.NOT_CONTACTED:
            row = self.connection.execute(
                "SELECT 1 FROM contacts WHERE assignment_id = ? AND student_id = ?", args
            ).fetchone()
            return Evidence(constraint, row is None, source, int(row is not None), self._observation_number)
        column = "submitted" if constraint == Constraint.NOT_SUBMITTED else "approved"
        row = self.connection.execute(
            f"SELECT {column}, version FROM {source} WHERE assignment_id = ? AND student_id = ?", args
        ).fetchone()
        if row is None:
            return Evidence(constraint, None, source, None, self._observation_number, "missing evidence record")
        return Evidence(constraint, not bool(row[column]), source, row["version"], self._observation_number)

    def _contact_result(self, intent: ReminderIntent, status: str) -> ExecutionResult | None:
        row = self.connection.execute(
            "SELECT outbox_id FROM contacts WHERE assignment_id = ? AND student_id = ?",
            (intent.assignment_id, intent.student_id),
        ).fetchone()
        if row is not None:
            return ExecutionResult(status, "reminder already recorded", intent.idempotency_key, row["outbox_id"])
        return None

    def execute(self, intent: ReminderIntent) -> ExecutionResult:
        """Recheck all guards and commit one outbox entry in one write lock.

        No cached observation is accepted as authorization. External changes
        serialized before this transaction are visible to its guards; writers
        serialized after the transaction cannot retroactively invalidate it.
        """
        if self.connection.in_transaction:
            raise RuntimeError("execute requires its own transaction")
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            if not self._known_identity(intent):
                result = ExecutionResult("blocked", "unknown identity", intent.idempotency_key)
            else:
                result = self._contact_result(intent, "already_committed")
                if result is None:
                    args = (intent.assignment_id, intent.student_id)
                    submission = self.connection.execute(
                        "SELECT submitted FROM submissions WHERE assignment_id = ? AND student_id = ?", args
                    ).fetchone()
                    extension = self.connection.execute(
                        "SELECT approved FROM extensions WHERE assignment_id = ? AND student_id = ?", args
                    ).fetchone()
                    if submission is None or extension is None:
                        result = ExecutionResult("blocked", "missing evidence record", intent.idempotency_key)
                    elif submission["submitted"]:
                        result = ExecutionResult("blocked", "assignment already submitted", intent.idempotency_key)
                    elif extension["approved"]:
                        result = ExecutionResult("blocked", "extension approved", intent.idempotency_key)
                    else:
                        cursor = self.connection.execute(
                            "INSERT INTO outbox (idempotency_key, assignment_id, student_id, request_id, message) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (
                                intent.idempotency_key,
                                *args,
                                intent.request_id,
                                f"Local reminder for {intent.student_id}: assignment {intent.assignment_id} is pending.",
                            ),
                        )
                        outbox_id = cursor.lastrowid
                        self.connection.execute(
                            "INSERT INTO contacts VALUES (?, ?, ?, ?)", (*args, intent.idempotency_key, outbox_id)
                        )
                        result = ExecutionResult("committed", "local outbox row committed", intent.idempotency_key, outbox_id)
            self.connection.commit()
            return result
        except BaseException:
            self.connection.rollback()
            raise

    def reconcile(self, intent: ReminderIntent) -> ExecutionResult:
        existing = self._contact_result(intent, "reconciled")
        if existing is not None:
            return existing
        return ExecutionResult("unresolved", "no committed reminder found; do not blindly retry", intent.idempotency_key)

    def outbox(self) -> list[dict]:
        return [dict(row) for row in self.connection.execute("SELECT * FROM outbox ORDER BY outbox_id")]
