import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import UUID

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
        self.assertIn("WHERE organization_id = %s", query)
        self.assertIn("claim_id IS NULL", query)
        self.assertIn("service_date IS NULL", query)
        self.assertEqual(str(params[0]), TENANT_ID)
        self.assertEqual(
            params[1:5],
            ("CLM-1", " Provider ", "Member", date(2026, 10, 15)),
        )

    def test_same_claim_lookup_uses_only_the_requested_tenant(self):
        tenant_b = "00000000-0000-0000-0000-000000000002"
        connections = [MagicMock(), MagicMock()]

        with patch.object(repo, "get_db_connection", side_effect=connections):
            for tenant_id, connection in zip((TENANT_ID, tenant_b), connections):
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.fetchall.return_value = []

                matches = repo.find_existing_disputes(
                    self.dispute,
                    organization_id=tenant_id,
                )

                self.assertEqual(matches, [])
                query, params = cursor.execute.call_args.args
                self.assertIn("WHERE organization_id = %s", query)
                self.assertEqual(params[0], UUID(tenant_id))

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

    def test_financial_amount_write_and_recovery_read_keep_decimal(self):
        self.dispute.update(
            amount=Decimal("100.01"),
            billedAmount=Decimal("999999999999.99"),
            claim={"billedAmount": Decimal("999999999999.99")},
        )
        write_connection = MagicMock()
        write_cursor = write_connection.cursor.return_value.__enter__.return_value
        write_cursor.fetchall.return_value = []
        with patch.object(repo, "get_db_connection", return_value=write_connection):
            repo.save_dispute(self.dispute, organization_id=TENANT_ID)

        insert_params = write_cursor.execute.call_args_list[2].args[1]
        self.assertEqual(insert_params["amount"], Decimal("100.01"))
        self.assertEqual(
            insert_params["billed_amount"],
            Decimal("999999999999.99"),
        )
        self.assertIn(
            '"billedAmount": "999999999999.99"',
            insert_params["claim"].getquoted().decode(),
        )

        read_connection = MagicMock()
        read_cursor = read_connection.cursor.return_value.__enter__.return_value
        read_cursor.fetchone.return_value = (
            "PD-TEST",
            "CLM-1",
            "Provider",
            "Member",
            date(2026, 10, 15),
            date(2026, 10, 16),
            date(2026, 11, 1),
            "Owner",
            Decimal("100.01"),
            Decimal("999999999999.99"),
            None,
            None,
            None,
            None,
            "",
            "Pre-IDR Review",
            "Pending",
            "",
            "",
            "",
            False,
            {"billedAmount": "999999999999.99"},
        )
        read_cursor.fetchall.return_value = []
        with patch.object(repo, "get_db_connection", return_value=read_connection):
            recovered = repo.find_dispute_by_workflow_execution_id(
                "00000000-0000-0000-0000-000000000002",
                TENANT_ID,
            )

        self.assertEqual(recovered["amount"], Decimal("100.01"))
        self.assertEqual(
            recovered["billedAmount"],
            Decimal("999999999999.99"),
        )
        self.assertEqual(
            recovered["claim"]["billedAmount"],
            Decimal("999999999999.99"),
        )

    def test_crm_list_is_tenant_scoped_and_preserves_money_as_strings(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (
                "PD-CRM", "CLM-CRM", "Provider", "Member",
                date(2026, 10, 15), date(2026, 10, 16), date(2027, 1, 1),
                "Reviewer", Decimal("100.00"), Decimal("500.00"),
                Decimal("400.00"), Decimal("350.00"), Decimal("50.00"),
                Decimal("0.00"), "Payment review", "Pre-IDR Review", "Pending",
                "Normal", "PROFESSIONAL", "11", False,
                UUID("00000000-0000-0000-0000-000000000088"),
                UUID("00000000-0000-0000-0000-000000000099"), "COMPLETED",
                {"PY-01": "COMPLETED"},
            )
        ]

        with patch.object(repo, "get_db_connection", return_value=connection):
            result = repo.list_crm_disputes(TENANT_ID, limit=25, offset=5)

        query, params = cursor.execute.call_args.args
        self.assertIn("WHERE d.organization_id = %s", query)
        self.assertIn("execution.organization_id = d.organization_id", query)
        self.assertEqual(params, (UUID(TENANT_ID), 25, 5))
        self.assertEqual(result[0]["amount"], "100.00")
        self.assertEqual(result[0]["claimRecordId"], "00000000-0000-0000-0000-000000000088")
        self.assertEqual(result[0]["workflowId"], "00000000-0000-0000-0000-000000000099")
        self.assertEqual(result[0]["agentStatus"], {"PY-01": "COMPLETED"})

    def test_crm_list_bounds_pagination_before_connecting(self):
        with patch.object(repo, "get_db_connection") as connect:
            with self.assertRaises(ValueError):
                repo.list_crm_disputes(TENANT_ID, limit=201)
            with self.assertRaises(ValueError):
                repo.list_crm_disputes(TENANT_ID, offset=-1)
        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
