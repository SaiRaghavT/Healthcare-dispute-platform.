import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from backend.app.modules.payer_preidr.repositories import dispute_repository


ORGANIZATION_ID = "00000000-0000-0000-0000-000000000001"


class SimilarDisputeRepositoryTests(unittest.TestCase):
    def test_historical_query_is_tenant_scoped_excludes_current_and_omits_member(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            (
                "PD-HIST-1",
                "CLM-HIST-1",
                "Example Provider",
                date(2026, 9, 10),
                Decimal("500.00"),
                Decimal("400.00"),
                Decimal("300.00"),
                "Billed amount differs from EOB.",
                "RECONCILIATION",
                "OPEN",
                "professional",
                "11",
                ["M54.5"],
                ["99213"],
            )
        ]
        with patch.object(
            dispute_repository,
            "get_db_connection",
            return_value=connection,
        ):
            result = dispute_repository.find_historical_disputes(
                "PD-CURRENT",
                ORGANIZATION_ID,
                limit=20,
            )

        query, params = cursor.execute.call_args.args
        self.assertIn("organization_id = %s AND id <> %s", query)
        self.assertNotIn("member", query.casefold())
        self.assertIn("claim -> 'diagnosisCodes'", query)
        self.assertIn("claim -> 'procedureCodes'", query)
        self.assertNotIn(", claim\n", query)
        self.assertEqual(str(params[0]), ORGANIZATION_ID)
        self.assertEqual(params[1:], ("PD-CURRENT", 20))
        self.assertEqual(result[0]["service_date"], "2026-09-10")
        self.assertEqual(result[0]["billed_amount"], Decimal("500.00"))
        self.assertEqual(
            result[0]["claim"],
            {"diagnosisCodes": ["M54.5"], "procedureCodes": ["99213"]},
        )

    def test_invalid_limit_is_rejected_before_database_access(self):
        with patch.object(
            dispute_repository,
            "get_db_connection",
        ) as connect:
            with self.assertRaises(ValueError):
                dispute_repository.find_historical_disputes(
                    "PD-CURRENT",
                    ORGANIZATION_ID,
                    limit=501,
                )
        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
