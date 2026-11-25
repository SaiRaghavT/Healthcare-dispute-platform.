import os
import unittest
from unittest.mock import patch

from backend.app.core.llm import (
    AIDocumentClassificationResult,
    SharedLLMService,
    set_shared_llm_service,
)
from backend.app.modules.payer_preidr.graph.document_intelligence_graph import (
    document_intelligence_graph,
    extract_document_node,
    finalize_node,
)

from backend.app.modules.payer_preidr.services.document_classification_service import (
    ClassificationResult,
)
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
    ExtractionResult,
)


class DocumentIntelligenceGraphTests(unittest.TestCase):

    def setUp(self):
        set_shared_llm_service(None)
        self._env_patch = patch.dict(
            os.environ,
            {"LLM_ENABLED": "true", "LLM_PROVIDER": "mock"},
        )
        self._env_patch.start()

    def tearDown(self):
        set_shared_llm_service(None)
        self._env_patch.stop()

    def test_processes_eob_document(self):
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-1001
        Member ID: MEM-2001
        Provider NPI: 1234567890
        Date of Service: 2026-10-15
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        """

        result = document_intelligence_graph.invoke({
            "filename": "sample_eob.txt",
            "content": content,
        })

        self.assertEqual(result["document_type"], "EOB")
        self.assertEqual(result["status"], "FIELDS_EXTRACTED")
        self.assertFalse(result["review_required"])

        self.assertEqual(
            result["extracted_fields"]["claim_id"],
            "CLM-1001",
        )
        self.assertEqual(
            result["extracted_fields"]["member_id"],
            "MEM-2001",
        )
        self.assertEqual(
            result["extracted_fields"]["provider_id"],
            "1234567890",
        )

    def test_routes_unknown_document_to_manual_review(self):
        classification = AIDocumentClassificationResult(
            document_type="UNKNOWN",
            confidence=0.0,
            rationale="No matching document indicators detected",
            key_indicators=[],
            source="LLM_MOCK",
            llm_status="MOCK",
            provider="mock",
            model="mock-model",
            ai_enrichment_available=True,
        )
        content = b"Claim Number: CLM-UNKNOWN-1\nBilled Amount: $250.00"

        with patch.object(
            SharedLLMService,
            "classify_document_ai_sync",
            return_value=classification,
        ):
            result = document_intelligence_graph.invoke({
                "filename": "unknown.txt",
                "content": content,
            })

        self.assertEqual(result["document_type"], "UNKNOWN")
        self.assertTrue(result["review_required"])
        self.assertEqual(
            result["status"],
            "NEEDS_MANUAL_REVIEW",
        )
        self.assertEqual(result["extracted_fields"]["claim_id"], "CLM-UNKNOWN-1")
        self.assertEqual(result["extracted_fields"]["billed_amount"], 250.0)
        self.assertTrue(result["review_reasons"])

    def test_one_missing_eob_mandatory_field_has_consistent_review_result(self):
        result = document_intelligence_graph.invoke({
            "filename": "incomplete-eob.txt",
            "content": (
                b"Explanation of Benefits\n"
                b"Claim Number: CLM-ONE-MISSING\n"
                b"Date of Service: 2026-10-15\n"
                b"Billed Amount: $1,500.00\n"
                b"Allowed Amount: $1,200.00\n"
            ),
        })

        self.assertEqual(result["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(result["review_required"])
        self.assertTrue(result["review_reasons"])
        self.assertEqual(
            result["extracted_fields"]["billed_amount"],
            1500.0,
        )

    def test_known_document_type_uses_its_own_required_fields(self):
        classification = AIDocumentClassificationResult(
            document_type="CLINICAL_NOTES",
            confidence=0.9,
            rationale="Clinical progress notes",
            key_indicators=["clinical notes"],
            source="LLM_MOCK",
            llm_status="MOCK",
            provider="mock",
            model="mock-model",
            ai_enrichment_available=True,
        )

        with patch.object(
            SharedLLMService,
            "classify_document_ai_sync",
            return_value=classification,
        ):
            result = document_intelligence_graph.invoke({
                "filename": "clinical-note.txt",
                "content": b"Member ID: MEM-CLINICAL-1\nDate of Service: 2026-10-16",
            })

        self.assertEqual(result["document_type"], "CLINICAL_NOTES")
        self.assertEqual(result["status"], "FIELDS_EXTRACTED")
        self.assertFalse(result["review_required"])
        self.assertIsNone(result["extracted_fields"]["claim_id"])
        self.assertIsNone(result["extracted_fields"]["billed_amount"])

    def test_finalize_normalizes_inconsistent_field_review_state(self):
        result = finalize_node(
            {
                "document_type": "EOB",
                "classification_confidence": 0.9,
                "classification_review_required": False,
                "field_extraction_review_required": True,
                "extracted_fields": {"claim_id": "CLM-REVIEW-1"},
                "review_reasons": [],
                "validation_errors": [],
                "conflicts": [],
                "recommended_actions": [],
            }
        )

        self.assertEqual(result["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(result["review_required"])
        self.assertTrue(result["review_reasons"])

    def test_routes_document_without_claim_fields_to_review(self):
        content = b"""
        Explanation of Benefits
        General information about insurance benefits.
        No claim identifiers or financial details available.
        """

        result = document_intelligence_graph.invoke({
            "filename": "incomplete_eob.txt",
            "content": content,
        })

        self.assertEqual(result["document_type"], "EOB")
        self.assertTrue(result["review_required"])
        self.assertEqual(
            result["status"],
            "NEEDS_MANUAL_REVIEW",
        )

    def test_returns_extracted_document_metadata(self):
        content = b"Explanation of Benefits. Claim Number: CLM-2001"

        result = document_intelligence_graph.invoke({
            "filename": "metadata.txt",
            "content": content,
        })

        self.assertEqual(result["filename"], "metadata.txt")
        self.assertEqual(result["file_type"], "txt")
        self.assertIsNone(result["page_count"])
        self.assertEqual(result["extraction_mode"], "DIGITAL_TEXT")
        self.assertEqual(result["extraction_provider"], "PY02_NATIVE")

    def test_readable_digital_pdf_is_not_replaced_by_mock_ocr(self):
        extraction = ExtractionResult(
            filename="mock-ocr-eob.pdf",
            file_type="pdf",
            extracted_text="Native digital claim text.",
            page_count=1,
            character_count=26,
            status="EXTRACTED",
            page_texts=("Native digital claim text.",),
        )

        with (
            patch(
                "backend.app.modules.payer_preidr.graph.document_intelligence_graph.extract_document_text",
                return_value=extraction,
            ),
            patch(
                "backend.app.modules.payer_preidr.graph.document_intelligence_graph.mock_ocr_adapter.extract",
                side_effect=AssertionError("Mock OCR must not replace digital text."),
            ),
        ):
            result = extract_document_node(
                {
                    "filename": "mock-ocr-eob.pdf",
                    "content": b"%PDF-digital",
                    "document_id": "doc-digital-1",
                }
            )

        self.assertEqual(result["extraction_mode"], "DIGITAL_TEXT")
        self.assertEqual(result["extraction_provider"], "PY02_NATIVE")
        self.assertEqual(result["document_id"], "doc-digital-1")

    def test_image_mock_ocr_preserves_document_size_limit(self):
        with self.assertRaisesRegex(DocumentExtractionError, "10 MB size limit"):
            extract_document_node(
                {
                    "filename": "mock-ocr-era.png",
                    "content": b"\x89PNG\r\n\x1a\n" + (b"x" * (10 * 1024 * 1024)),
                }
            )

    def test_image_ocr_routes_mock_fixture_through_modular_adapter(self):
        from tests.unit.test_mock_ocr_adapter import _fixture_content
        png_content = _fixture_content("era-remittance")
        result = extract_document_node(
            {
                "filename": "mock-ocr-era.png",
                "content": png_content,
                "document_id": "doc-era-test",
            }
        )
        self.assertEqual(result["extraction_mode"], "MOCK_OCR")
        self.assertEqual(result["extraction_provider"], "MOCK_OCR")
        self.assertIn("MOCK-CLM-ERA-2001", result["extracted_text"])

    def test_image_ocr_without_fixture_raises_when_no_real_ocr_engine(self):
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        with self.assertRaisesRegex(DocumentExtractionError, "Genuine OCR engine"):
            extract_document_node(
                {
                    "filename": "unregistered-scan.png",
                    "content": png_bytes,
                    "document_id": "doc-no-ocr",
                }
            )

    def test_modular_ocr_adapter_dispatch_and_mock_fallback(self):
        from backend.app.modules.payer_preidr.services.real_ocr_adapter import (
            ModularOCRAdapter,
            RealOCREngineUnavailableError,
        )
        from tests.unit.test_mock_ocr_adapter import _fixture_content

        adapter = ModularOCRAdapter(engine="auto")
        # With fixture marker, delegates to mock
        fixture_bytes = _fixture_content("scanned-eob")
        mock_res = adapter.extract("mock-ocr-eob.pdf", fixture_bytes, document_id="doc-eob-1")
        self.assertEqual(mock_res.extraction_mode, "MOCK_OCR")

        # Without fixture marker and no genuine engine configured, raises
        with self.assertRaises(RealOCREngineUnavailableError):
            adapter.extract("photo.png", b"\x89PNG\r\n\x1a\nraw-image", document_id="doc-raw")

    def test_rejects_unsupported_file_type(self):
        with self.assertRaises(DocumentExtractionError):
            document_intelligence_graph.invoke({
                "filename": "sample.exe",
                "content": b"Invalid file",
            })

    def test_routes_conflicting_amounts_to_manual_review(self):
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-9901
        Billed Amount: $500.00
        Allowed Amount: $800.00
        """

        result = document_intelligence_graph.invoke({
            "filename": "conflict.txt",
            "content": content,
        })

        self.assertTrue(result["review_required"])
        self.assertEqual(result["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(len(result["conflicts"]) > 0)
        self.assertTrue(any("exceeds billed" in r for r in result["review_reasons"]))

    def test_preserves_classifier_review_requirement_above_graph_threshold(self):
        classification = AIDocumentClassificationResult(
            document_type="EOB",
            confidence=0.52,
            rationale="Borderline EOB indicators",
            key_indicators=["explanation of benefits"],
            source="LLM_MOCK",
            llm_status="MOCK",
            provider="mock",
            model="mock-model",
            ai_enrichment_available=True,
        )
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-SYN-1001
        Date of Service: 2026-10-15
        Billed Amount: $1,200.00
        Allowed Amount: $1,000.00
        Paid Amount: $800.00
        """

        with patch.object(
            SharedLLMService,
            "classify_document_ai_sync",
            return_value=classification,
        ):
            result = document_intelligence_graph.invoke(
                {"filename": "low-confidence-eob.txt", "content": content}
            )

        self.assertTrue(result["review_required"])
        self.assertEqual(result["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(any("0.52" in r for r in result["review_reasons"]))

    def test_graph_populates_enrichment_metadata(self):
        content = b"""
        Explanation of Benefits
        Claim Number: CLM-8801
        Date of Service: 2026-10-15
        Billed Amount: $1,200.00
        Allowed Amount: $1,000.00
        Paid Amount: $800.00
        """

        result = document_intelligence_graph.invoke({
            "filename": "enriched.txt",
            "content": content,
        })

        self.assertIn("field_confidences", result)
        self.assertIn("overall_quality", result)
        self.assertIn("field_evidence", result)
        self.assertIn("normalized_values", result)
        self.assertGreater(result["overall_quality"], 0.70)

    def test_conflict_across_pdf_pages_preserves_page_provenance(self):
        pages = (
            "Explanation of Benefits\n"
            "Claim Number: CLM-PAGES-1\n"
            "Date of Service: 2026-10-15\n"
            "Billed Amount: $1,500.00\n"
            "Allowed Amount: $1,200.00\n"
            "Paid Amount: $900.00",
            "Paid Amount: $850.00",
        )
        extraction = ExtractionResult(
            filename="multi-page.pdf",
            file_type="pdf",
            extracted_text="\n".join(pages),
            page_count=2,
            character_count=sum(map(len, pages)),
            status="EXTRACTED",
            page_texts=pages,
        )
        classification = ClassificationResult(
            document_type="EOB",
            confidence=0.9,
            matched_keywords=("explanation of benefits",),
            status="CLASSIFIED",
            method="ML",
            review_required=False,
        )

        with (
            patch(
                "backend.app.modules.payer_preidr.graph.document_intelligence_graph.extract_document_text",
                return_value=extraction,
            ),
        ):
            result = document_intelligence_graph.invoke({
                "filename": "multi-page.pdf",
                "content": b"%PDF-test",
            })

        conflict = next(
            item for item in result["field_conflicts"]
            if item["field_name"] == "paid_amount"
        )
        self.assertIsNone(result["extracted_fields"]["paid_amount"])
        self.assertTrue(result["review_required"])
        self.assertEqual(
            [candidate["location"]["page"] for candidate in conflict["candidates"]],
            [1, 2],
        )
        self.assertEqual(result["page_count"], 2)


if __name__ == "__main__":
    unittest.main()
