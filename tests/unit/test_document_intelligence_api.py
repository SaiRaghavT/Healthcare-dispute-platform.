import io
import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

from backend.app.core.llm import set_shared_llm_service
from backend.app.main import app
from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)


class DocumentIntelligenceAPITests(unittest.TestCase):

    def setUp(self):
        set_shared_llm_service(None)
        self._env_patch = patch.dict(
            os.environ,
            {"LLM_ENABLED": "true", "LLM_PROVIDER": "mock"},
        )
        self._env_patch.start()
        self.client = TestClient(app)

    def tearDown(self):
        set_shared_llm_service(None)
        self._env_patch.stop()

    def test_analyze_eob_document_success(self):
        eob_content = (
            b"Explanation of Benefits\n"
            b"Claim Number: CLM-3001\n"
            b"Member ID: MEM-4001\n"
            b"Provider NPI: 1234567890\n"
            b"Date of Service: 2026-10-15\n"
            b"Billed Amount: $1,500.00\n"
            b"Allowed Amount: $1,200.00\n"
            b"Paid Amount: $900.00\n"
            b"Diagnosis: E11.9, I10\n"
            b"Procedure Code: 99213\n"
        )

        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={
                "file": ("eob_sample.txt", io.BytesIO(eob_content), "text/plain"),
            },
        )

        self.assertEqual(response.status_code, 200)
        json_data = response.json()
        self.assertTrue(json_data["success"])

        data = json_data["data"]
        self.assertEqual(data["document_type"], "EOB")
        self.assertEqual(data["status"], "FIELDS_EXTRACTED")
        self.assertFalse(data["review_required"])
        self.assertEqual(data["extracted_fields"]["claim_id"], "CLM-3001")
        self.assertEqual(data["extracted_fields"]["billed_amount"], "1500.00")

        # Verify ML/NLP metadata present
        self.assertIn("field_confidences", data)
        self.assertIn("overall_quality", data)
        self.assertIn("class_probabilities", data)
        self.assertGreater(data["overall_quality"], 0.70)

        # --- PY-03 Compatibility Verification ---
        dispute = {
            "id": "DIS-1001",
            "claimId": "CLM-3001",
            "serviceDate": "2026-10-15",
            "billedAmount": 1500,
            "allowedAmount": 1200,
            "paidAmount": 900,
            "claim": {
                "diagnosisCodes": ["E11.9", "I10"],
            },
        }

        recon_result = claim_reconciliation_agent.run(
            dispute=dispute,
            document_result=data,
        )

        self.assertEqual(recon_result["status"], "RECONCILED")
        self.assertFalse(recon_result["review_required"])
        self.assertEqual(recon_result["summary"]["matched_fields"], 6)

    def test_standalone_reconciliation_serializes_financial_values_as_strings(self):
        response = self.client.post(
            "/api/payer-preidr/reconciliation/run",
            json={
                "dispute": {
                    "claimId": "CLM-3010",
                    "serviceDate": "2026-10-15",
                    "billedAmount": 1500,
                },
                "document_result": {
                    "status": "FIELDS_EXTRACTED",
                    "review_required": False,
                    "extracted_fields": {
                        "claim_id": "CLM-3010",
                        "service_date": "2026-10-15",
                        "billed_amount": 1500,
                    },
                },
            },
        )

        self.assertEqual(response.status_code, 200)
        comparison = response.json()["data"]["comparisons"]["billed_amount"]
        self.assertEqual(comparison["dispute_value"], "1500.00")
        self.assertEqual(comparison["document_value"], "1500.00")

    def test_analyze_unknown_document_routes_to_manual_review(self):
        unknown_content = b"Unrelated corporate facilities memo regarding kitchen refrigerators."

        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={
                "file": ("memo.txt", io.BytesIO(unknown_content), "text/plain"),
            },
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["document_type"], "UNKNOWN")
        self.assertEqual(data["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(data["review_required"])
        self.assertTrue(len(data["review_reasons"]) > 0)

        # Verify PY-03 receives document review required
        dispute = {
            "id": "DIS-1002",
            "claimId": "CLM-9999",
        }
        recon_result = claim_reconciliation_agent.run(
            dispute=dispute,
            document_result=data,
        )
        self.assertEqual(recon_result["status"], "DOCUMENT_REVIEW_REQUIRED")
        self.assertTrue(recon_result["review_required"])

    def test_analyze_rejects_unsupported_file_type(self):
        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={
                "file": ("malware.exe", io.BytesIO(b"executable content"), "application/octet-stream"),
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Unsupported file type", response.json()["detail"])

    def test_analyze_rejects_empty_file(self):
        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={
                "file": ("empty.txt", io.BytesIO(b""), "text/plain"),
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("document content", response.json()["detail"].lower())

    def test_analyze_rejects_oversized_upload_before_processing(self):
        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={
                "file": (
                    "large.txt",
                    io.BytesIO(b"x" * (10 * 1024 * 1024 + 1)),
                    "text/plain",
                ),
            },
        )

        self.assertEqual(response.status_code, 413)

    def test_request_body_middleware_rejects_excessive_multipart_body(self):
        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={
                "file": (
                    "large.txt",
                    io.BytesIO(b"x" * (12 * 1024 * 1024)),
                    "text/plain",
                ),
            },
        )

        self.assertEqual(response.status_code, 413)

    def test_analyze_rejects_mismatched_file_extension_and_content(self):
        response = self.client.post(
            "/api/payer-preidr/documents/analyze",
            files={"file": ("document.pdf", b"not a pdf", "application/pdf")},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "Uploaded document content is invalid.")


if __name__ == "__main__":
    unittest.main()
