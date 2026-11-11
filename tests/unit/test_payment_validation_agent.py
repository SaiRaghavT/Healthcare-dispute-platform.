import unittest
from unittest.mock import patch

from backend.app.modules.payer_preidr.agents.payment_validation_agent import (
    PaymentValidationAgent,
)


class PaymentValidationAgentTests(unittest.TestCase):
    def setUp(self):
        self.inputs = {
            "dispute": {"amount": "10", "billedAmount": "20"},
            "document_result": {"extracted_fields": {}},
            "reconciliation_result": {"status": "INSUFFICIENT_DATA"},
            "validation_result": {"status": "REVIEW_REQUIRED", "issues": []},
        }

    def test_validates_inputs_and_returns_structured_result(self):
        result = PaymentValidationAgent().validate(**self.inputs)

        self.assertEqual(result["agent_id"], "PY-06")
        self.assertIn(result["status"], ("PASSED", "INCOMPLETE", "REVIEW_REQUIRED"))
        self.assertIn("validated_amounts", result)
        self.assertIn("rules_evaluated", result)

    def test_rejects_invalid_input_safely(self):
        for field in self.inputs:
            invalid = dict(self.inputs)
            invalid[field] = None
            with self.subTest(field=field), self.assertRaisesRegex(
                ValueError, f"valid {field} mapping"
            ):
                PaymentValidationAgent().validate(**invalid)

    def test_rejects_invalid_extracted_fields(self):
        invalid = dict(self.inputs)
        invalid["document_result"] = {"extracted_fields": []}

        with self.assertRaisesRegex(ValueError, "could not be processed"):
            PaymentValidationAgent().validate(**invalid)

    def test_service_errors_are_sanitized(self):
        with patch(
            "backend.app.modules.payer_preidr.agents.payment_validation_agent.validate_payment",
            side_effect=ValueError("sensitive source details"),
        ):
            with self.assertRaisesRegex(ValueError, "could not be processed") as raised:
                PaymentValidationAgent().validate(**self.inputs)

        self.assertNotIn("sensitive", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
