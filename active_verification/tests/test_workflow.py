"""Tests for independent evidence, transactional eligibility and idempotency."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from pathlib import Path
import tempfile
import unittest

from acv.workflow import (
    ACVReadScheduler,
    CONSTRAINTS,
    AmbiguousCommitError,
    Constraint,
    ReminderIntent,
    SQLiteReminderStore,
    WorkflowController,
)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteReminderStore()
        self.intent = ReminderIntent("assignment", "student", "request-1")
        self.store.seed_student("assignment", "student")

    def tearDown(self):
        self.store.close()

    def test_eligible_student_commits_one_local_outbox_row(self):
        result = WorkflowController(self.store, self.store).run(self.intent)
        self.assertEqual(result.result.status, "committed")
        self.assertEqual(len(self.store.outbox()), 1)
        self.assertEqual(len([event for event in result.audit if event["stage"] == "observe"]), 3)

    def test_submission_and_extension_each_block_direct_execute(self):
        for column in ("submission", "extension"):
            with self.subTest(column=column):
                if column == "submission":
                    self.store.set_submission(self.intent, True)
                else:
                    self.store.set_submission(self.intent, False)
                    self.store.set_extension(self.intent, True)
                self.assertEqual(self.store.execute(self.intent).status, "blocked")
                self.assertEqual(self.store.outbox(), [])

    def test_stale_evidence_cannot_authorize_after_extension_approval(self):
        cached = {key: self.store.read(self.intent, key) for key in CONSTRAINTS}
        self.assertTrue(all(item.satisfied for item in cached.values()))
        self.store.set_extension(self.intent, True)
        self.assertTrue(cached[Constraint.NO_APPROVED_EXTENSION].satisfied)
        result = self.store.execute(self.intent)
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.reason, "extension approved")
        self.assertEqual(self.store.outbox(), [])

    def test_stale_evidence_cannot_authorize_after_submission(self):
        before = self.store.read(self.intent, Constraint.NOT_SUBMITTED)
        self.store.set_submission(self.intent, True)
        after = self.store.read(self.intent, Constraint.NOT_SUBMITTED)
        self.assertTrue(before.satisfied)
        self.assertFalse(after.satisfied)
        self.assertEqual(after.version, before.version + 1)
        self.assertEqual(self.store.execute(self.intent).status, "blocked")

    def test_request_id_variations_cannot_duplicate_reminder(self):
        first = self.store.execute(self.intent)
        retry = ReminderIntent("assignment", "student", "completely-different-request")
        self.assertEqual(retry.idempotency_key, self.intent.idempotency_key)
        second = self.store.execute(retry)
        self.assertEqual(first.status, "committed")
        self.assertEqual(second.status, "already_committed")
        self.assertEqual(first.outbox_id, second.outbox_id)
        self.assertEqual(len(self.store.outbox()), 1)
        with self.assertRaises(FrozenInstanceError):
            self.intent.student_id = "someone-else"

    def test_missing_records_and_unknown_identity_fail_closed(self):
        with self.store.connection:
            self.store.connection.execute("DELETE FROM extensions")
        observation = self.store.read(self.intent, Constraint.NO_APPROVED_EXTENSION)
        self.assertIsNone(observation.satisfied)
        self.assertEqual(self.store.execute(self.intent).status, "blocked")
        unknown = ReminderIntent("assignment", "missing")
        self.assertTrue(all(self.store.read(unknown, key).satisfied is None for key in CONSTRAINTS))
        self.assertEqual(self.store.execute(unknown).status, "blocked")
        self.assertEqual(self.store.outbox(), [])

    def test_historical_contact_blocks_without_creating_outbox(self):
        self.store.seed_student("assignment", "prior-contact", already_contacted=True)
        intent = ReminderIntent("assignment", "prior-contact")
        self.assertFalse(self.store.read(intent, Constraint.NOT_CONTACTED).satisfied)
        result = self.store.execute(intent)
        self.assertEqual(result.status, "already_committed")
        self.assertIsNone(result.outbox_id)
        self.assertEqual(self.store.outbox(), [])

    def test_ambiguous_commit_is_reconciled_without_second_execute(self):
        store = self.store

        class LostResponse:
            calls = 0

            def execute(self, intent):
                self.calls += 1
                store.execute(intent)
                raise AmbiguousCommitError("response lost")

            def reconcile(self, intent):
                return store.reconcile(intent)

        boundary = LostResponse()
        run = WorkflowController(store, boundary).run(self.intent)
        self.assertEqual(run.result.status, "reconciled")
        self.assertEqual(boundary.calls, 1)
        self.assertEqual(len(store.outbox()), 1)
        self.assertEqual(run.audit[-1]["stage"], "reconcile")

    def test_unresolved_response_does_not_trigger_retry(self):
        store = self.store

        class UnknownResponse:
            calls = 0
            reconciliations = 0

            def execute(self, intent):
                self.calls += 1
                raise AmbiguousCommitError("outcome unavailable")

            def reconcile(self, intent):
                self.reconciliations += 1
                return store.reconcile(intent)

        boundary = UnknownResponse()
        controller = WorkflowController(store, boundary)
        result = controller.run(self.intent)
        self.assertEqual(result.result.status, "unresolved")
        retry = ReminderIntent("assignment", "student", "different-request-id")
        second_result = controller.run(retry)
        self.assertEqual(second_result.result.status, "unresolved")
        self.assertEqual(boundary.calls, 1)
        self.assertEqual(boundary.reconciliations, 2)
        self.assertEqual([item["stage"] for item in second_result.audit], ["reconcile"])
        self.assertEqual(store.outbox(), [])

    def test_reconciliation_error_retains_pending_identity(self):
        store = self.store

        class FailedReconciliation:
            calls = 0
            reconciliations = 0

            def execute(self, intent):
                self.calls += 1
                raise AmbiguousCommitError("outcome unavailable")

            def reconcile(self, intent):
                self.reconciliations += 1
                if self.reconciliations == 1:
                    raise OSError("history service unavailable")
                return store.reconcile(intent)

        boundary = FailedReconciliation()
        controller = WorkflowController(store, boundary)
        with self.assertRaisesRegex(OSError, "history service unavailable"):
            controller.run(self.intent)
        result = controller.run(ReminderIntent("assignment", "student", "new-request-id"))
        self.assertEqual(result.result.status, "unresolved")
        self.assertEqual(boundary.calls, 1)
        self.assertEqual(boundary.reconciliations, 2)

    def test_failure_after_outbox_insert_rolls_back_contact_and_outbox(self):
        self.store.connection.execute(
            "CREATE TRIGGER reject_contact BEFORE INSERT ON contacts BEGIN "
            "SELECT RAISE(ABORT, 'injected ledger failure'); END"
        )
        with self.assertRaisesRegex(Exception, "injected ledger failure"):
            self.store.execute(self.intent)
        self.assertEqual(self.store.outbox(), [])
        self.assertTrue(self.store.read(self.intent, Constraint.NOT_CONTACTED).satisfied)

    def test_concurrent_connections_commit_only_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workflow.sqlite"
            with SQLiteReminderStore(path) as setup:
                setup.seed_student("assignment", "student")

            def attempt(index):
                with SQLiteReminderStore(path) as store:
                    return store.execute(ReminderIntent("assignment", "student", str(index))).status

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(attempt, range(8)))
            self.assertEqual(results.count("committed"), 1)
            self.assertEqual(results.count("already_committed"), 7)
            with SQLiteReminderStore(path) as check:
                self.assertEqual(len(check.outbox()), 1)

    def test_unknown_evidence_can_recover_on_a_later_attempt(self):
        intent = ReminderIntent("assignment", "new-student")
        controller = WorkflowController(self.store, self.store, ACVReadScheduler())
        self.assertEqual(controller.run(intent).result.status, "deferred")
        self.store.seed_student("assignment", "new-student")
        self.assertEqual(controller.run(intent).result.status, "committed")

    def test_demo_exercises_acv_race_and_reconciliation(self):
        from examples.student_workflow import run_demo

        report = run_demo()
        scenarios = {item["scenario"]: item for item in report["scenarios"]}
        self.assertEqual(report["outbox_count"], 2)
        self.assertEqual(scenarios["eligible"]["result"]["status"], "committed")
        for name in ("submitted", "extension", "contacted", "missing-student"):
            self.assertEqual(scenarios[name]["result"]["status"], "deferred")
        race = scenarios["extension-approved-after-check"]
        self.assertTrue(all(event["satisfied"] for event in race["audit"] if event["stage"] == "observe"))
        self.assertEqual(race["result"]["status"], "blocked")
        self.assertEqual(scenarios["ambiguous-response-reconciled"]["result"]["status"], "reconciled")
        self.assertEqual(report["retry_with_different_request_id"]["status"], "already_committed")
        self.assertEqual(report, run_demo())


if __name__ == "__main__":
    unittest.main()
