import os
import unittest
from unittest.mock import patch

from backend.app.core.llm import set_shared_llm_service
from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    DocumentIntelligenceAgent,
)

from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
)


class DocumentIntelligenceAgentTests(unittest.TestCase):

    def setUp(self):
        set_shared_llm_service(None)
        self._env_patch = patch.dict(
            os.environ,
            {"LLM_ENABLED": "true", "LLM_PROVIDER": "mock"},
        )
        self._env_patch.start()
        self.agent = DocumentIntelligenceAgent()

    def tearDown(self):
        set_shared_llm_service(None)
        self._env_patch.stop()

    def test_processes_eob_document(self):
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-3001
        Member ID: MEM-4001
        Provider NPI: 1234567890
        Date of Service: 2026-10-15
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        """

        result = self.agent.process_document(
            filename="sample_eob.txt",
            content=content,
        )

        self.assertEqual(result["document_type"], "EOB")
        self.assertEqual(result["status"], "FIELDS_EXTRACTED")
        self.assertFalse(result["review_required"])
        self.assertEqual(
            result["extracted_fields"]["claim_id"],
            "CLM-3001",
        )

    def test_unknown_document_requires_review(self):
        result = self.agent.process_document(
            filename="unknown.txt",
            content=b"General unrelated document information.",
        )

        self.assertEqual(result["document_type"], "UNKNOWN")
        self.assertTrue(result["review_required"])
        self.assertEqual(
            result["status"],
            "NEEDS_MANUAL_REVIEW",
        )

    def test_rejects_missing_filename(self):
        with self.assertRaises(ValueError):
            self.agent.process_document(
                filename=" ",
                content=b"Some document content",
            )

    def test_rejects_empty_content(self):
        with self.assertRaises(ValueError):
            self.agent.process_document(
                filename="sample.txt",
                content=b"",
            )

    def test_rejects_unsupported_file_type(self):
        with self.assertRaises(DocumentExtractionError):
            self.agent.process_document(
                filename="sample.exe",
                content=b"Invalid file",
            )

    # --- New ML/NLP Enhanced Agent Tests ---

    def test_returns_ml_nlp_enrichment_fields(self):
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-3001
        Member ID: MEM-4001
        Provider NPI: 1234567890
        Date of Service: 2026-10-15
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        Diagnosis: J18.9
        Procedure Code: 99213
        """

        result = self.agent.process_document(
            filename="sample_eob.txt",
            content=content,
        )

        self.assertIn("classification_method", result)
        self.assertIn("class_probabilities", result)
        self.assertIn("field_confidences", result)
        self.assertIn("overall_quality", result)
        self.assertIn("field_evidence", result)
        self.assertIn("normalized_values", result)
        self.assertIn("review_reasons", result)
        self.assertIn("recommended_actions", result)
        self.assertEqual(result["extraction_provider"], "PY02_NATIVE")
        self.assertEqual(result["extraction_mode"], "DIGITAL_TEXT")
        self.assertTrue(result["source_references"])
        self.assertGreater(result["overall_quality"], 0.70)
        self.assertEqual(result["field_confidences"]["claim_id"], 0.95)

    def test_financial_conflict_requires_manual_review(self):
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-3001
        Billed Amount: $1,000.00
        Allowed Amount: $1,500.00
        """

        result = self.agent.process_document(
            filename="conflict_eob.txt",
            content=content,
        )

        self.assertTrue(result["review_required"])
        self.assertEqual(result["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(any("exceeds billed" in r for r in result["review_reasons"]))
        self.assertTrue(len(result["recommended_actions"]) > 0)

    def test_missing_critical_claim_id_requires_manual_review(self):
        content = b"""
        Explanation of Benefits
        Member ID: MEM-4001
        Date of Service: 2026-10-15
        Billed Amount: $1,500.00
        """

        result = self.agent.process_document(
            filename="no_claim_id.txt",
            content=content,
        )

        self.assertTrue(result["review_required"])
        self.assertEqual(result["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(any("Claim ID" in r for r in result["review_reasons"]))


if __name__ == "__main__":
    unittest.main()
