import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from backend.app.modules.payer_preidr.repositories import dispute_repository as repo

TENANT_ID = "00000000-0000-0000-0000-000000000001"


class DisputeRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.dispute = {
            "id": "PD-TEST",
            "claimId": "CLM-1",
            "provider": " Provider ",
            "member": "Member",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-10-16",
            "deadline": "2026-11-01",
            "assignedUser": "Owner",
            "amount": "5.25",
            "currentStage": "Pre-IDR Review",
            "status": "Pending",
            "claim": {},
            "auditHistory": [{
                "date": "2026-10-16",
                "timestamp": "2026-10-16T00:00:00+00:00",
                "action": "Created",
                "user": "Owner",
            }],
        }

    def test_invalid_amount_fails_before_connecting(self):
        self.dispute["amount"] = "NaN"
        with patch.object(repo, "get_db_connection") as connect:
            with self.assertRaises(ValueError):
                repo.save_dispute(self.dispute, organization_id=TENANT_ID)
        connect.assert_not_called()

    def test_duplicate_lookup_is_tenant_scoped(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        with patch.object(repo, "get_db_connection", return_value=connection):
            repo.find_existing_disputes(self.dispute, TENANT_ID)

        query, params = cursor.execute.call_args.args
        self.assertIn("AND organization_id = %s", query)
        self.assertEqual(str(params[-1]), TENANT_ID)

    def test_audit_failure_rolls_back_dispute_transaction(self):
        connection = MagicMock()
        cursor = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = []
        cursor.execute.side_effect = [None, None, RuntimeError("audit failed")]

        with patch.object(repo, "get_db_connection", return_value=connection):
            with self.assertRaisesRegex(RuntimeError, "audit failed"):
                repo.save_dispute(self.dispute, organization_id=TENANT_ID)

        connection.__exit__.assert_called_once()
        self.assertIsNotNone(connection.__exit__.call_args.args[0])
        connection.close.assert_called_once()

    def test_final_duplicate_check_returns_all_matches(self):
        connection = MagicMock()
        cursor = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [
            ("PD-A", "CLM-1", "Provider", "Member", date(2026, 10, 15)),
            ("PD-B", "CLM-1", "Provider", "Member", date(2026, 10, 15)),
        ]

        with patch.object(repo, "get_db_connection", return_value=connection):
            with self.assertRaises(repo.DuplicateDisputeError) as raised:
                repo.save_dispute(self.dispute, organization_id=TENANT_ID)

        self.assertEqual([row["id"] for row in raised.exception.matches], ["PD-A", "PD-B"])
        self.assertIn("pg_advisory_xact_lock", cursor.execute.call_args_list[0].args[0])
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
