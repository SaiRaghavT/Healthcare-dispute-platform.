import unittest
from unittest.mock import patch

from backend.app.modules.payer_preidr.graph.payment_validation_graph import (
    payment_validation_graph,
)


class PaymentValidationGraphTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "dispute": {"amount": "10", "billedAmount": "20"},
            "document_result": {"extracted_fields": {}},
            "reconciliation_result": {"status": "INSUFFICIENT_DATA"},
            "validation_result": {"status": "REVIEW_REQUIRED", "issues": []},
        }

    def test_executes_agent_and_returns_predictable_result(self):
        result = payment_validation_graph.invoke(self.state)

        self.assertIn("payment_validation_result", result)
        self.assertEqual(result["payment_validation_result"]["agent_id"], "PY-06")
        self.assertNotIn("error", result)

    def test_invalid_input_returns_graph_error(self):
        invalid = {**self.state, "document_result": None}

        result = payment_validation_graph.invoke(invalid)

        self.assertIn("error", result)
        self.assertNotIn("payment_validation_result", result)

    def test_agent_failure_returns_safe_graph_error(self):
        with patch(
            "backend.app.modules.payer_preidr.graph.payment_validation_graph.payment_validation_agent.validate",
            side_effect=ValueError("private details"),
        ):
            result = payment_validation_graph.invoke(self.state)

        self.assertEqual(result["error"], "Payment validation could not be completed.")
        self.assertNotIn("private", result["error"])


if __name__ == "__main__":
    unittest.main()
