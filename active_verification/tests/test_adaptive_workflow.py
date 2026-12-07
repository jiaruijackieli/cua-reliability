"""Integration checks for observation-conditioned reads and local execution."""
import unittest

from acv.workflow import ACVReadScheduler, ReminderIntent, SQLiteReminderStore, WorkflowController


class AdaptiveWorkflowTests(unittest.TestCase):
    def test_adverse_first_observation_stops_remaining_reads(self):
        with SQLiteReminderStore() as store:
            store.seed_student("assignment", "student", submitted=True)
            controller = WorkflowController(store, store, ACVReadScheduler(planner="adaptive"))
            run = controller.run(ReminderIntent("assignment", "student"))
            self.assertEqual(run.result.status, "deferred")
            self.assertEqual(sum(r["stage"] == "observe" for r in run.audit), 1)
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_adaptive_scheduler_reaches_transactional_boundary_and_deduplicates(self):
        with SQLiteReminderStore() as store:
            store.seed_student("assignment", "student")
            for request in ("first", "changed"):
                controller = WorkflowController(store, store, ACVReadScheduler(planner="adaptive"))
                run = controller.run(ReminderIntent("assignment", "student", request))
                if request == "first":
                    self.assertEqual(run.result.status, "committed")
                    self.assertTrue(all(len(r["constraints"]) == 1 for r in run.audit
                                        if r["stage"] == "schedule" and r["kind"] == "verify"))
                else:
                    self.assertEqual(run.result.status, "deferred")
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 1)

    def test_unknown_scheduler_mode_rejected(self):
        with self.assertRaises(ValueError):
            ACVReadScheduler(planner="unknown")


if __name__ == "__main__":
    unittest.main()
