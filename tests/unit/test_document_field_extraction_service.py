import unittest

from backend.app.modules.payer_preidr.services.document_field_extraction_service import (
    extract_document_fields,
)


class DocumentFieldExtractionTests(unittest.TestCase):

    def test_extracts_claim_and_member_ids(self):
        result = extract_document_fields(
            "Claim Number: CLM-1001\nMember ID: MEM-2001"
        )

        self.assertEqual(result.claim_id, "CLM-1001")
        self.assertEqual(result.member_id, "MEM-2001")

    def test_extracts_provider_id(self):
        result = extract_document_fields(
            "Provider NPI: 1234567890"
        )

        self.assertEqual(result.provider_id, "1234567890")

    def test_extracts_service_date_iso(self):
        result = extract_document_fields(
            "Date of Service: 2026-10-15"
        )

        self.assertEqual(result.service_date, "2026-10-15")

    def test_extracts_service_date_us_format(self):
        result = extract_document_fields(
            "Service Date: 10/15/2026"
        )

        self.assertEqual(result.service_date, "10/15/2026")

    def test_extracts_financial_amounts(self):
        result = extract_document_fields(
            """
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """
        )

        self.assertEqual(result.billed_amount, 1500.00)
        self.assertEqual(result.allowed_amount, 1200.00)
        self.assertEqual(result.paid_amount, 900.00)

    def test_extracts_diagnosis_codes(self):
        result = extract_document_fields(
            "Diagnosis: J18.9 and E11.9"
        )

        self.assertIn("J18.9", result.diagnosis_codes)
        self.assertIn("E11.9", result.diagnosis_codes)

    def test_extracts_procedure_codes(self):
        result = extract_document_fields(
            "Procedure Code: 99213"
        )

        self.assertIn("99213", result.procedure_codes)

    def test_missing_fields_are_none(self):
        result = extract_document_fields(
            "General document without claim details."
        )

        self.assertIsNone(result.claim_id)
        self.assertIsNone(result.member_id)
        self.assertIsNone(result.billed_amount)
        self.assertEqual(result.status, "NEEDS_REVIEW")

    def test_rejects_empty_text(self):
        with self.assertRaises(ValueError):
            extract_document_fields("")

    # --- New NLP, Validation & Scoring Tests ---

    def test_field_confidences_and_overall_quality(self):
        text = """
        Claim Number: CLM-1001
        Date of Service: 2026-10-15
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        Provider NPI: 1234567890
        Member ID: MEM-2001
        Diagnosis: J18.9
        Procedure Code: 99213
        """
        result = extract_document_fields(text)

        self.assertEqual(result.status, "FIELDS_EXTRACTED")
        self.assertFalse(result.review_required)
        self.assertGreater(result.overall_quality, 0.85)
        self.assertEqual(result.field_confidences["claim_id"], 0.95)
        self.assertEqual(result.field_confidences["provider_id"], 0.98)

    def test_date_normalization_textual_format(self):
        text = "Date of Service: October 15, 2026"
        result = extract_document_fields(text)

        self.assertEqual(result.normalized_values["service_date"], "2026-10-15")
        self.assertEqual(result.service_date, "2026-10-15")

    def test_detects_financial_conflict_allowed_exceeds_billed(self):
        text = """
        Claim ID: CLM-5001
        Billed Amount: $1,000.00
        Allowed Amount: $1,200.00
        """
        result = extract_document_fields(text)

        self.assertTrue(result.review_required)
        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(any("exceeds billed" in c for c in result.conflicts))
        self.assertTrue(any("exceeds billed" in r for r in result.review_reasons))

    def test_detects_financial_conflict_paid_exceeds_billed(self):
        text = """
        Claim ID: CLM-5002
        Billed Amount: $1,000.00
        Paid Amount: $1,500.00
        """
        result = extract_document_fields(text)

        self.assertTrue(result.review_required)
        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(any("exceeds billed" in c for c in result.conflicts))

    def test_detects_invalid_provider_npi(self):
        text = """
        Claim Number: CLM-6001
        Provider NPI: 12345
        """
        result = extract_document_fields(text)

        self.assertTrue(result.review_required)
        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(any("NPI" in err for err in result.validation_errors))

    def test_source_text_traceability(self):
        text = "Claim Number: CLM-7001\nBilled Amount: $2,500.00"
        result = extract_document_fields(text)

        self.assertIn("claim_id", result.field_evidence)
        self.assertIn("CLM-7001", result.field_evidence["claim_id"])
        self.assertIn("billed_amount", result.field_evidence)
        self.assertIn("2,500.00", result.field_evidence["billed_amount"])

    def test_force_regex_fallback_mode(self):
        text = "Claim Number: CLM-8001"
        result = extract_document_fields(text, force_regex=True)

        self.assertEqual(result.claim_id, "CLM-8001")
        self.assertEqual(result.method, "REGEX_FALLBACK")

    def test_supports_layout_and_label_variations(self):
        text = """
        Tracking #: TRK-99001
        Subscriber ID: SUB-88001
        Rendering NPI: 9876543210
        DOS: 2026-11-01
        Total Charges: $3,200.00
        Contracted Rate: $2,800.00
        Net Paid: $2,500.00
        Diagnosis: M54.5
        CPT: 99214
        """
        result = extract_document_fields(text)

        self.assertEqual(result.claim_id, "TRK-99001")
        self.assertEqual(result.member_id, "SUB-88001")
        self.assertEqual(result.provider_id, "9876543210")
        self.assertEqual(result.service_date, "2026-11-01")
        self.assertEqual(result.billed_amount, 3200.00)
        self.assertEqual(result.allowed_amount, 2800.00)
        self.assertEqual(result.paid_amount, 2500.00)
        self.assertIn("M54.5", result.diagnosis_codes)
        self.assertIn("99214", result.procedure_codes)


if __name__ == "__main__":
    unittest.main()
