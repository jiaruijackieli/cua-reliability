# Local integration and deployment boundary

Run `python examples/student_workflow.py` from the repository root. The command
uses an in-memory SQLite database and prints deterministic JSON containing every
scheduling decision, independent evidence read, execution outcome, and local
outbox row. It accesses no user account and sends no message. All student IDs,
records, and model parameters are synthetic.

The example implements an explicitly authored requirement:

> Queue one reminder for a student who has not submitted, has no approved
> extension, and has not already been contacted for this assignment.

Requirement extraction from natural language is outside this implementation.
The three constraint bindings are supplied as code. Contact uniqueness is scoped
to `(assignment_id, student_id)`; a different assignment is a distinct reminder.
If an application requires globally unique contact across assignments, its
semantic identity and database uniqueness constraint must change together.

## Verification and execution serve different purposes

`ACVReadScheduler` translates observations into the probabilistic core's evidence
ledger and calls `choose_acv`. The controller performs only the selected reads,
then asks again whether to verify, act, or defer. The clock advances by logical
decision steps. The example uses illustrative priors, drift, sensor error, and
costs; these parameters are not learned from real student data. Even though the
SQLite reads are exact at their read times, the illustrative scheduling model
assumes nonzero source error. `VerifyAllScheduler` is also available as a reference.

`ACVReadScheduler(planner="adaptive")` selects the exact finite-opportunity
adaptive solver and returns one read at a time. Run
`python examples/adaptive_workflow.py` for an actual SQLite example: an eligible
record reaches the local outbox, while a submitted record stops verification
after its first adverse reading. The default `planner="bundle"` preserves the
original demo. The logical clock and illustrative sensor assumptions still
apply; this integration is not evidence of calibrated application probabilities.

`SQLiteReminderStore.execute` is a separate deterministic safeguard. Under one
SQLite `BEGIN IMMEDIATE` transaction, it checks current submission, extension,
and contact records, inserts one local outbox entry, and records the contact.
Missing submission, extension, or identity records cause a blocked result.
Absence of a contact row means not previously contacted only because this local
database is the complete authoritative contact history (a closed-world assumption).
A unique constraint on assignment and
student prevents arbitrary request-ID changes from bypassing idempotency. The
immutable action intent derives its idempotency key from this semantic identity.

This transaction provides a clear linearization point: source mutations that
commit before it are checked, and mutations that serialize after it occur after
the action. It cannot prevent an extension from being approved after a valid
commit. No stronger temporal guarantee is claimed.

The demo includes a student who submitted, a student with an extension, a
historical contact, an unknown student, an extension approved between verification
and execution, and a lost acknowledgement after commit. The race produces a
blocked action despite earlier favorable evidence. The lost acknowledgement is
resolved by querying the semantic action key, without repeating execution.

## Adapter protocol

An integration supplies two independent interfaces:

* `EvidenceSource.read(intent, constraint)` returns satisfied, unsatisfied, or
  unknown, together with a source, source version when available, and observation
  identity. A missing row must not silently mean that a requirement is satisfied
  unless the adapter explicitly establishes complete authoritative enumeration,
  as the local contact-history table does.
* `ExecutionBoundary.execute(intent)` returns a committed, already committed, or
  blocked outcome. An uncertain response raises `AmbiguousCommitError`;
  `reconcile(intent)` queries authoritative action history and returns reconciled
  or unresolved. The controller never blindly retries an ambiguous action.

The controller retains each pending semantic action identity before invoking
execution. Later `run` calls for the same assignment/student reconcile that
pending intent first, even when the caller changes its request ID. If the outcome
remains unresolved or reconciliation raises an error, the pending identity is
retained and execution is not repeated. This journal is **in memory only**.
Process restart or controller replacement requires a durable pending-action
journal and/or an independently idempotent downstream adapter; the generic
controller alone does not guarantee safety across restarts. SQLite's persistent
semantic uniqueness constraint remains a separate protection when a file-backed
database is used.

The read scheduler is injectable, as are the evidence source and action boundary.
A production adapter must bind constraint semantics, use stable entity IDs, define
authoritative source ownership, calibrate costs and transition/error models,
and account for elapsed time while other computer-use actions take place.
This demo's observation counter and decision clock are reproducible laboratory
conventions, not substitutes for timestamps in a deployed integration.

SQLite can atomically combine source checks and the local outbox because they
share one database. Browser, spreadsheet, and email applications generally
cannot. An API exposing conditional writes, revision preconditions, or a server
transaction may support a stronger boundary, but that capability must be verified
for that service. If an adapter lacks it, ACV reduces model-estimated risk and
cannot eliminate time-of-check/time-of-use races. A remote email send may also
lack idempotency or reliable reconciliation; an unresolved result must be retained
for review instead of claimed as exactly-once delivery. This implementation
guarantees at most one **local outbox record**, not at-most-once real email delivery.

## Validation and remaining evaluation

The workflow tests cover stale extension and submission observations, missing
records, historical contacts, changed request IDs, frozen intents, rollback after
an injected ledger failure, concurrent connections, and ambiguous outcomes.
The integration example exercises the ACV bridge and emits an inspectable trace.

The [boundary benchmark](../results/workflow_boundary/report.md) adds real
file-backed SQLite runs with forced writer interleavings, independent SQL
action-time checks and replayable database snapshots. All comparison arms share
the same semantic uniqueness and atomic outbox/contact insertion, isolating guard
placement from deduplication. It fixes action intent to test execution separately
from sensing. Run `python -m acv.workflow_benchmark --verify-existing` to restore
every saved snapshot and recompute its oracle outcomes.

Real computer-use evaluation has not been run. A subsequent study should bind
these interfaces to permissioned sandbox applications, record real read/action
latencies and source changes, compare ACV with the same baseline schedulers, and
report violations, completed valid actions, excess deferrals, reconciliation
failures, and verification cost. Evaluation should separately report applications
with atomic execution support and those with observation-only safeguards.
