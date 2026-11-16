import unittest
from unittest.mock import patch

from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)


class DataValidationAgentTests(unittest.TestCase):

    def setUp(self):
        self.dispute = {
            "id": "PD-1001",
            "claimId": "CLM-3001",
            "provider": "Apex Health Systems",
            "member": "Jane Doe",
            "serviceDate": "2026-10-15",
            "receivedDate": "2026-10-20",
            "deadline": "2026-11-20",
            "amount": 300.0,
            "billedAmount": 1500.0,
            "allowedAmount": 1200.0,
            "paidAmount": 900.0,
        }

        self.document_result = {
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {
                "claim_id": "CLM-3001",
                "service_date": "2026-10-15",
                "billed_amount": 1500.0,
                "allowed_amount": 1200.0,
                "paid_amount": 900.0,
            },
        }

    def test_agent_validates_complete_package(self):
        result = data_validation_agent.validate(
            dispute=self.dispute,
            document_result=self.document_result,
        )

        self.assertEqual(result["status"], "VALID")
        self.assertTrue(result["is_valid"])
        self.assertFalse(result["review_required"])
        self.assertIn("summary", result)
        self.assertIn("issues_by_category", result)

    def test_agent_detects_incomplete_package(self):
        incomplete_dispute = {
            "id": "PD-1002",
            "claimId": "",
            "provider": "",
        }

        result = data_validation_agent.validate(
            dispute=incomplete_dispute,
        )

        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertFalse(result["is_valid"])
        self.assertTrue(result["review_required"])
        self.assertGreater(len(result["issues"]), 0)

    def test_agent_rejects_invalid_dispute_input(self):
        with self.assertRaises(ValueError):
            data_validation_agent.validate(
                dispute=None,
            )

    def test_agent_rejects_invalid_document_input(self):
        with self.assertRaises(ValueError):
            data_validation_agent.validate(
                dispute=self.dispute,
                document_result="invalid-doc",
            )

    def test_agent_does_not_convert_service_exception_to_success(self):
        with patch(
            "backend.app.modules.payer_preidr.graph.data_validation_graph.validate_dispute_package",
            side_effect=RuntimeError("synthetic validation failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "synthetic validation failure"):
                data_validation_agent.validate(
                    dispute=self.dispute,
                    document_result=self.document_result,
                )


if __name__ == "__main__":
    unittest.main()
