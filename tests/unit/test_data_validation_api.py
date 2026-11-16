import unittest
from fastapi.testclient import TestClient

from backend.app.main import app


class DataValidationAPITests(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)
        self.valid_payload = {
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
                "allowedAmount": 1200.0,
                "paidAmount": 900.0,
                "claim": {
                    "diagnosisCodes": ["E11.9", "I10"],
                },
            },
            "document_result": {
                "status": "FIELDS_EXTRACTED",
                "review_required": False,
                "extracted_fields": {
                    "claim_id": "CLM-3001",
                    "service_date": "2026-10-15",
                    "billed_amount": 1500.0,
                    "allowed_amount": 1200.0,
                    "paid_amount": 900.0,
                    "diagnosis_codes": ["E11.9", "I10"],
                },
            },
        }

    def test_api_validates_package_successfully(self):
        response = self.client.post(
            "/api/payer-preidr/validation/validate",
            json=self.valid_payload,
        )

        self.assertEqual(response.status_code, 200)
        json_data = response.json()
        self.assertTrue(json_data["success"])
        self.assertIn("data", json_data)
        self.assertEqual(json_data["data"]["status"], "VALID")
        self.assertTrue(json_data["data"]["is_valid"])

    def test_api_run_alias_endpoint(self):
        response = self.client.post(
            "/api/payer-preidr/validation/run",
            json=self.valid_payload,
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])

    def test_api_rejects_missing_dispute(self):
        response = self.client.post(
            "/api/payer-preidr/validation/validate",
            json={"dispute": None},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("dispute", response.json()["detail"].lower())

    def test_api_detects_conflict_package(self):
        conflict_payload = {
            "dispute": {
                **self.valid_payload["dispute"],
                "allowedAmount": 2000.0,  # exceeds billed 1500.0
            },
            "document_result": self.valid_payload["document_result"],
        }

        response = self.client.post(
            "/api/payer-preidr/validation/validate",
            json=conflict_payload,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["status"], "CONFLICTS_DETECTED")
        self.assertFalse(data["is_valid"])

    def test_api_serializes_decimal_findings_and_returns_stable_rule_ids(self):
        payload = {
            "dispute": {
                **self.valid_payload["dispute"],
                "billedAmount": 1500.125,
            },
            "document_result": self.valid_payload["document_result"],
        }

        response = self.client.post(
            "/api/payer-preidr/validation/validate",
            json=payload,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        finding = next(
            issue
            for issue in data["issues_by_category"]["FORMAT"]
            if issue["field"] == "billedAmount"
        )
        self.assertEqual(
            finding["rule_id"],
            "format.amount.billedAmount",
        )
        self.assertEqual(finding["dispute_value"], "1500.125")
        rule_ids = [rule["rule_id"] for rule in data["rule_details"]]
        self.assertEqual(len(rule_ids), len(set(rule_ids)))
        self.assertIn(
            "format.amount.billedAmount",
            rule_ids,
        )

    def test_checkpoint_3_end_to_end_reconciliation_and_validation(self):
        from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
            claim_reconciliation_agent,
        )

        dispute = self.valid_payload["dispute"]
        doc_result = self.valid_payload["document_result"]

        # PY-03 Claim Reconciliation
        recon_result = claim_reconciliation_agent.run(
            dispute=dispute,
            document_result=doc_result,
        )
        self.assertEqual(recon_result["status"], "RECONCILED")

        # PY-04 Data Validation Checkpoint 3
        response = self.client.post(
            "/api/payer-preidr/validation/validate",
            json={
                "dispute": dispute,
                "document_result": doc_result,
                "reconciliation_result": recon_result,
            },
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["status"], "VALID")
        self.assertTrue(data["is_valid"])
        self.assertFalse(data["review_required"])


if __name__ == "__main__":
    unittest.main()
