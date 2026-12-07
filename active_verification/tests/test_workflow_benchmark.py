"""Independent checks of schedule injection, oracle sensitivity, and replay."""

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from acv.workflow_benchmark import ARMS, CASES, inspect_database, run_case


class WorkflowBenchmarkTests(unittest.TestCase):
    def test_transactional_arm_all_adversarial_cases(self):
        for case in CASES:
            with self.subTest(case=case):
                row = run_case(case, "transactional", parallel_workers=4)
                self.assertEqual(row["oracle"]["unsafe_actions"], 0)
                self.assertEqual(row["oracle"]["duplicate_excess"], 0)
                self.assertEqual(row["oracle"]["orphaned_actions"], 0)
                expected_action = case in {
                    "eligible", "submission_after_guard", "extension_after_guard",
                    "extension_after_commit", "changed_request_ids", "lost_acknowledgement",
                    "parallel_duplicate_commits", "restart_retry",
                }
                self.assertEqual(row["oracle"]["committed_actions"], int(expected_action))

    def test_oracle_detects_deliberately_unguarded_unsafe_commits(self):
        for case in ("submitted_initial", "extension_initial", "missing_extension",
                     "stale_submission", "stale_extension"):
            with self.subTest(case=case):
                row = run_case(case, "unguarded")
                self.assertEqual(row["oracle"]["unsafe_actions"], 1)
                self.assertEqual(row["oracle"]["safe_actions"], 0)
                self.assertTrue(row["oracle"]["violations"][0]["constraints"])

    def test_read_then_act_rechecks_stale_cache_but_has_admission_race(self):
        for fact in ("submission", "extension"):
            with self.subTest(fact=fact):
                stale = run_case(f"stale_{fact}", "read_then_act")
                self.assertTrue(all(observation["satisfied"] for observation in stale["advisory_reads"]))
                self.assertEqual(stale["oracle"]["committed_actions"], 0)
                raced = run_case(f"{fact}_after_guard", "read_then_act")
                self.assertTrue(all(observation["satisfied"] for observation in raced["guard_reads"]))
                self.assertEqual(raced["oracle"]["unsafe_actions"], 1)
                self.assertEqual(raced["oracle"]["mutations"][0]["outbox_count"], 0)

    def test_transaction_serializes_attempted_writer_after_commit(self):
        for fact in ("submission", "extension"):
            with self.subTest(fact=fact):
                row = run_case(f"{fact}_after_guard", "transactional")
                request = next(event for event in row["events"] if event["phase"] == "mutation_requested_after_guard")
                self.assertEqual(request["outcome"], "write_lock_busy")
                self.assertEqual(row["oracle"]["mutations"][0]["outbox_count"], 1)
                self.assertEqual(row["oracle"]["unsafe_actions"], 0)
                self.assertEqual(row["oracle"]["safe_actions"], 1)

    def test_shared_identity_and_acknowledgement_controls(self):
        for arm in ARMS:
            with self.subTest(arm=arm):
                for case in ("changed_request_ids", "lost_acknowledgement", "parallel_duplicate_commits", "restart_retry"):
                    row = run_case(case, arm, parallel_workers=4)
                    self.assertEqual(row["oracle"]["committed_actions"], 1)
                    self.assertEqual(row["oracle"]["duplicate_excess"], 0)
                pending = run_case("unresolved_acknowledgement", arm)
                self.assertEqual(pending["boundary_calls"], 1)
                self.assertEqual(pending["oracle"]["committed_actions"], 0)
                self.assertEqual([event["stage"] for event in pending["controller_audits"][1]["audit"]], ["reconcile"])

    def test_post_commit_mutation_does_not_retroactively_invalidate_action(self):
        row = run_case("extension_after_commit", "transactional")
        self.assertEqual(row["oracle"]["actions"][0]["approved"], 0)
        self.assertEqual(row["oracle"]["mutations"][0]["unsafe_value"], 1)
        self.assertEqual(row["oracle"]["mutations"][0]["outbox_count"], 1)
        self.assertEqual(row["oracle"]["safe_actions"], 1)

    def test_saved_sql_snapshot_replays_exactly_and_oracle_detects_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "case.sql"
            row = run_case("extension_after_guard", "read_then_act", snapshot_path=snapshot)
            with sqlite3.connect(":memory:") as replay:
                replay.executescript(snapshot.read_text())
                self.assertEqual(inspect_database(replay), row["oracle"])
                replay.execute("DELETE FROM oracle_actions")
                with self.assertRaisesRegex(AssertionError, "cover every"):
                    inspect_database(replay)
            # Every raw record is valid JSON, including protocol enum values.
            self.assertEqual(json.loads(json.dumps(row))["oracle"], row["oracle"])


if __name__ == "__main__":
    unittest.main()
