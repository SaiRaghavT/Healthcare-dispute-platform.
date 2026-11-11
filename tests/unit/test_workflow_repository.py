import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

from backend.app.modules.payer_preidr.repositories import workflow_repository as repo


class WorkflowRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.execution_id = str(uuid4())
        self.lease_token = str(uuid4())
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.organization_id = "00000000-0000-0000-0000-000000000001"

    def test_create_inserts_initial_history_only_for_new_execution(self):
        self.cursor.rowcount = 1
        self.cursor.fetchone.return_value = (self.execution_id, "hash")
        with (
            patch.object(repo, "get_db_connection", return_value=self.connection),
            patch.object(repo, "_seal_json", return_value=b"encrypted-json"),
            patch.object(repo, "encrypt_workflow_value", return_value=b"encrypted-content"),
        ):
            result = repo.create_or_get_execution(
                self.execution_id,
                "key",
                "hash",
                {"claimId": "CLM-1"},
                ".txt",
                b"content",
                organization_id=self.organization_id,
            )

        self.assertTrue(result["created"])
        self.assertEqual(result["id"], self.execution_id)
        self.assertEqual(self.cursor.execute.call_count, 3)
        self.assertIn(
            "ON CONFLICT (organization_id, idempotency_key) DO NOTHING",
            self.cursor.execute.call_args_list[0].args[0],
        )
        initial_status = self.cursor.execute.call_args_list[0].args[1][9].adapted
        self.assertEqual(initial_status["PY-06"], "PENDING")

    def test_idempotency_key_cannot_be_reused_with_different_request(self):
        self.cursor.fetchone.return_value = (self.execution_id, "original")
        with (
            patch.object(repo, "get_db_connection", return_value=self.connection),
            patch.object(repo, "_seal_json", return_value=b"encrypted-json"),
            patch.object(repo, "encrypt_workflow_value", return_value=b"encrypted-content"),
        ):
            with self.assertRaises(repo.IdempotencyConflict):
                repo.create_or_get_execution(
                    self.execution_id,
                    "key",
                    "different",
                    {},
                    ".txt",
                    b"content",
                    organization_id=self.organization_id,
                )

    def test_completed_workflow_cannot_be_claimed_again(self):
        self.cursor.fetchone.return_value = (
            "COMPLETED",
            None,
            1,
            [],
            {},
            {},
        )
        with patch.object(repo, "get_db_connection", return_value=self.connection):
            claim = repo.claim_execution(self.execution_id, self.organization_id)

        self.assertEqual(claim, {"state": "COMPLETED"})
        self.assertEqual(self.cursor.execute.call_count, 1)
        self.assertIn("FOR UPDATE", self.cursor.execute.call_args.args[0])
        self.assertIn("organization_id = %s", self.cursor.execute.call_args.args[0])

    def test_status_query_is_tenant_scoped(self):
        self.cursor.fetchone.return_value = None
        with patch.object(repo, "get_db_connection", return_value=self.connection):
            result = repo.get_execution_status(
                self.execution_id,
                self.organization_id,
            )

        self.assertIsNone(result)
        query, params = self.cursor.execute.call_args.args
        self.assertIn("organization_id = %s", query)
        self.assertEqual(str(params[1]), self.organization_id)

    def test_history_query_is_tenant_scoped(self):
        self.cursor.fetchall.return_value = []
        with patch.object(repo, "get_db_connection", return_value=self.connection):
            result = repo.get_execution_history(
                self.execution_id,
                self.organization_id,
            )

        self.assertEqual(result, [])
        query, params = self.cursor.execute.call_args.args
        self.assertIn("w.organization_id = %s", query)
        self.assertEqual(str(params[1]), self.organization_id)

    def test_expired_running_workflow_can_be_reclaimed(self):
        self.cursor.fetchone.return_value = (
            "RUNNING",
            datetime.now(timezone.utc) - timedelta(seconds=1),
            0,
            [],
            {"PY-01": "COMPLETED"},
            {},
        )
        with patch.object(repo, "get_db_connection", return_value=self.connection):
            claim = repo.claim_execution(self.execution_id, self.organization_id)

        self.assertEqual(claim["state"], "CLAIMED")
        self.assertIn("lease_token", claim)
        self.assertEqual(self.cursor.execute.call_count, 3)
        self.assertIn("completed_at = NULL", self.cursor.execute.call_args_list[1].args[0])

    def test_retryable_failure_is_blocked_after_retry_limit(self):
        self.cursor.fetchone.return_value = (
            "PARTIAL",
            None,
            repo.MAX_RECOVERY_RETRIES,
            [{"retryable": True}],
            {"PY-01": "COMPLETED", "PY-02": "FAILED"},
            {},
        )
        with patch.object(repo, "get_db_connection", return_value=self.connection):
            claim = repo.claim_execution(self.execution_id, self.organization_id)

        self.assertEqual(claim, {"state": "BLOCKED"})
        self.assertEqual(self.cursor.execute.call_count, 3)
        self.assertIn("recovery_status = 'BLOCKED'", self.cursor.execute.call_args_list[1].args[0])

    def test_checkpoint_persists_agent_and_duration_and_requires_lease(self):
        self.cursor.rowcount = 1
        with (
            patch.object(repo, "get_db_connection", return_value=self.connection),
            patch.object(repo, "_seal_json", return_value=b"encrypted-state"),
        ):
            repo.checkpoint(
                self.execution_id,
                self.organization_id,
                self.lease_token,
                "PY-01",
                {"PY-01": "COMPLETED"},
                [],
                {"last_duration_ms": 4},
            )

        update_sql, update_params = self.cursor.execute.call_args_list[0].args
        event_sql, event_params = self.cursor.execute.call_args_list[1].args
        self.assertIn(
            "WHERE id = %s AND organization_id = %s AND lease_token = %s",
            update_sql,
        )
        self.assertEqual(update_sql.count("%s"), len(update_params))
        self.assertIn("duration_ms", event_sql)
        self.assertEqual(event_sql.count("%s"), len(event_params))
        self.assertEqual(event_params[1], "COMPLETED")

    def test_retryable_recovery_failure_remains_recoverable(self):
        self.cursor.rowcount = 1
        with (
            patch.object(repo, "get_db_connection", return_value=self.connection),
            patch.object(repo, "_seal_json", return_value=b"encrypted-state"),
        ):
            repo.checkpoint(
                self.execution_id,
                self.organization_id,
                self.lease_token,
                "PY-02",
                {"PY-01": "COMPLETED", "PY-02": "FAILED"},
                [{"agent": "PY-02", "code": "DOCUMENT_TIMEOUT", "retryable": True}],
                {"last_duration_ms": 30_000},
                overall_status="PARTIAL",
                dispute_id="PD-1",
            )

        update_params = self.cursor.execute.call_args_list[0].args[1]
        self.assertTrue(update_params[8])


if __name__ == "__main__":
    unittest.main()
