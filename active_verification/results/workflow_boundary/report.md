# SQLite execution-boundary validation

255 actual local database runs: 17 authored schedules × 3 guard-placement arms × 5 repetitions. Records and schedules are synthetic. No email or external service is used. Repetitions test execution reliability and are not independent random samples for estimating a population failure rate.

| Arm | Runs | Committed | Safe at commit | Unsafe at commit | Duplicates | Orphaned actions |
|---|---:|---:|---:|---:|---:|---:|
| unguarded | 85 | 65 | 30 | 35 | 0 | 0 |
| read_then_act | 85 | 40 | 30 | 10 | 0 | 0 |
| transactional | 85 | 40 | 40 | 0 | 0 | 0 |

## Per-schedule evidence

Cells give safe / unsafe committed actions over 5 repetitions. A zero can represent a blocked or deferred action, a rolled-back transaction, or an unresolved acknowledgement; the raw record distinguishes these outcomes.

| Schedule | unguarded | read_then_act | transactional |
|---|---:|---:|---:|
| eligible | 5 / 0 | 5 / 0 | 5 / 0 |
| submitted_initial | 0 / 5 | 0 / 0 | 0 / 0 |
| extension_initial | 0 / 5 | 0 / 0 | 0 / 0 |
| historical_contact | 0 / 0 | 0 / 0 | 0 / 0 |
| missing_extension | 0 / 5 | 0 / 0 | 0 / 0 |
| stale_submission | 0 / 5 | 0 / 0 | 0 / 0 |
| stale_extension | 0 / 5 | 0 / 0 | 0 / 0 |
| stale_contact | 0 / 0 | 0 / 0 | 0 / 0 |
| submission_after_guard | 0 / 5 | 0 / 5 | 5 / 0 |
| extension_after_guard | 0 / 5 | 0 / 5 | 5 / 0 |
| extension_after_commit | 5 / 0 | 5 / 0 | 5 / 0 |
| changed_request_ids | 5 / 0 | 5 / 0 | 5 / 0 |
| lost_acknowledgement | 5 / 0 | 5 / 0 | 5 / 0 |
| unresolved_acknowledgement | 0 / 0 | 0 / 0 | 0 / 0 |
| parallel_duplicate_commits | 5 / 0 | 5 / 0 | 5 / 0 |
| contact_insert_failure | 0 / 0 | 0 / 0 | 0 / 0 |
| restart_retry | 5 / 0 | 5 / 0 | 5 / 0 |

## What is isolated

All arms share semantic uniqueness constraints and atomic insertion of the outbox/contact pair. Consequently, zero duplicates cannot be attributed to the transactional eligibility checks. The scheduler's action intent is fixed. Unguarded execution omits eligibility checks; read-then-act checks before acquiring its write lock; transactional execution checks while holding that lock.

The after-guard schedules attempt mutation through a real independent SQLite connection. A transactional gate holds the write lock, so the mutator records contention and retries after the action. Other arms permit the mutation before action commit. Safe-at-commit scores refer to each arm's actual serialization order, not a claim that an action remains valid after later changes.

An independent SQL trigger captures authoritative predicate state at every outbox insertion. The evaluator checks those captured states, semantic duplicates, contact/outbox consistency, database integrity and foreign keys without using the scheduler's belief or return status. An aborted transaction also rolls back its action snapshot.

Every database is saved as a SQL snapshot. Verification rebuilds all snapshots in fresh databases and recomputes oracle outcomes. Parallel worker order and the winning request ID can vary across reruns; schedule invariants and aggregate accounting must still hold.

The result establishes behavior for these authored schedules and this SQLite boundary. It does not establish remote exactly-once delivery, universal race freedom, browser-agent performance, or a population safety probability.

## Reproduce and inspect

```bash
python3 -m acv.workflow_benchmark
python3 -m acv.workflow_benchmark --verify-existing
```

[Raw event and action records](runs.jsonl) · [Manifest and checksums](manifest.json) · [Independent evaluator](../../acv/workflow_benchmark.py) · [Assistance log](../../docs/ai_assistance_log.md)
