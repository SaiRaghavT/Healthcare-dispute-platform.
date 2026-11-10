import unittest

from backend.app.modules.payer_preidr.graph.data_validation_graph import (
    data_validation_graph,
)


class DataValidationGraphTests(unittest.TestCase):

    def test_graph_executes_validation_workflow(self):
        state = {
            "dispute": {
                "id": "PD-1001",
                "claimId": "CLM-3001",
                "provider": "Apex Health Systems",
                "member": "Jane Doe",
                "serviceDate": "2026-10-15",
                "receivedDate": "2026-10-20",
                "deadline": "2026-11-20",
                "amount": 300.0,
                "billedAmount": 1500.0,
            },
            "document_result": {
                "status": "FIELDS_EXTRACTED",
                "extracted_fields": {
                    "claim_id": "CLM-3001",
                    "billed_amount": 1500.0,
                },
            },
        }

        output = data_validation_graph.invoke(state)

        self.assertIn("validation_result", output)
        val_res = output["validation_result"]
        self.assertIn("status", val_res)
        self.assertIn("is_valid", val_res)
        self.assertIn("summary", val_res)

    def test_graph_catches_invalid_input(self):
        state = {
            "dispute": "invalid-dispute-string",
        }

        output = data_validation_graph.invoke(state)

        self.assertIn("error", output)
        self.assertNotIn("validation_result", output)


if __name__ == "__main__":
    unittest.main()
