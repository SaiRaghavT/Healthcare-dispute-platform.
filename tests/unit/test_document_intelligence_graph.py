import unittest

from backend.app.modules.payer_preidr.graph.document_intelligence_graph import (
    document_intelligence_graph,
)

from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
)


class DocumentIntelligenceGraphTests(unittest.TestCase):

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
        content = b"General document containing unrelated information."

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


if __name__ == "__main__":
    unittest.main()
