import unittest
from decimal import Decimal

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

        self.assertEqual(result.billed_amount, Decimal("1500.00"))
        self.assertEqual(result.allowed_amount, Decimal("1200.00"))
        self.assertEqual(result.paid_amount, Decimal("900.00"))
        self.assertIsInstance(result.normalized_values["billed_amount"], Decimal)

    def test_handles_parenthesized_and_rejects_malformed_financial_values(self):
        negative = extract_document_fields(
            "Billed Amount: ($1,500.00)"
        )
        self.assertEqual(negative.billed_amount, Decimal("-1500.00"))
        self.assertTrue(negative.review_required)
        self.assertTrue(negative.validation_errors)

        for value in ("1,2.00", "12.345", "not-an-amount"):
            with self.subTest(value=value):
                result = extract_document_fields(f"Billed Amount: {value}")
                self.assertIsNone(result.billed_amount)
                self.assertTrue(result.review_required)
                self.assertTrue(
                    any("Invalid Billed amount format" in error
                        for error in result.validation_errors)
                )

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

    def test_large_valid_amount_remains_decimal(self):
        result = extract_document_fields("Billed Amount: 999999999999.99")
        self.assertEqual(result.billed_amount, Decimal("999999999999.99"))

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

    def test_one_missing_eob_mandatory_field_requires_review_and_preserves_fields(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9001
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            """,
            document_type="EOB",
        )

        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(result.review_required)
        self.assertTrue(result.review_reasons)
        self.assertIn("Paid Amount", result.review_reasons[0])
        self.assertEqual(result.claim_id, "CLM-9001")
        self.assertEqual(result.billed_amount, Decimal("1500.00"))
        self.assertEqual(result.allowed_amount, Decimal("1200.00"))

    def test_multiple_missing_eob_mandatory_fields_are_reported(self):
        result = extract_document_fields(
            "Claim Number: CLM-9002\nBilled Amount: $1,500.00",
            document_type="EOB",
        )

        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(result.review_required)
        self.assertIn("Date of Service", result.review_reasons[0])
        self.assertIn("Allowed Amount", result.review_reasons[0])
        self.assertIn("Paid Amount", result.review_reasons[0])

    def test_era_requires_all_payment_fields(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-ERA-1
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Paid Amount: $900.00
            """,
            document_type="ERA",
        )

        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(result.review_required)
        self.assertTrue(any("Allowed Amount" in reason for reason in result.review_reasons))
        self.assertEqual(result.billed_amount, Decimal("1500.00"))
        self.assertEqual(result.paid_amount, Decimal("900.00"))

    def test_required_fields_vary_by_document_type(self):
        claim_form = extract_document_fields(
            """
            Claim Number: CLM-9003
            Member ID: MEM-2003
            Provider NPI: 1234567890
            Date of Service: 2026-10-15
            Billed Amount: $800.00
            """,
            document_type="CLAIM_FORM",
        )
        clinical_note = extract_document_fields(
            "Member ID: MEM-2004\nDate of Service: 2026-10-16",
            document_type="CLINICAL_NOTES",
        )
        appeal_letter = extract_document_fields(
            "Claim Number: CLM-9005",
            document_type="APPEAL_LETTER",
        )

        for result in (claim_form, clinical_note, appeal_letter):
            self.assertEqual(result.status, "FIELDS_EXTRACTED")
            self.assertFalse(result.review_required)
            self.assertEqual(result.review_reasons, ())
        self.assertIsNone(claim_form.allowed_amount)
        self.assertIsNone(claim_form.paid_amount)

    def test_complete_eob_has_consistent_success_status(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9006
            Member ID: MEM-2006
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """,
            document_type="EOB",
        )

        self.assertEqual(result.status, "FIELDS_EXTRACTED")
        self.assertFalse(result.review_required)
        self.assertEqual(result.review_reasons, ())

    def test_unknown_document_type_requires_review_and_preserves_fields(self):
        result = extract_document_fields(
            "Claim Number: CLM-9007\nBilled Amount: $100.00",
            document_type="UNKNOWN",
        )

        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(result.review_required)
        self.assertTrue(any("Unknown document type" in reason for reason in result.review_reasons))
        self.assertEqual(result.claim_id, "CLM-9007")
        self.assertEqual(result.billed_amount, Decimal("100.00"))

    def test_review_required_never_coexists_with_success_status(self):
        result = extract_document_fields(
            "Claim Number: CLM-9008\nDate of Service: 2026-10-15",
            document_type="EOB",
        )

        self.assertEqual(result.review_required, result.status == "NEEDS_REVIEW")
        self.assertTrue(result.review_reasons)

    def test_repeated_amount_with_equivalent_formatting_is_not_a_conflict(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9100
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Billed Amount: 1500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """,
            document_type="EOB",
        )

        self.assertEqual(result.billed_amount, Decimal("1500.00"))
        self.assertEqual(result.field_conflicts, ())
        self.assertFalse(any("billed_amount" in item for item in result.conflicts))
        self.assertEqual(len(result.field_candidates["billed_amount"]), 2)
        self.assertEqual(
            {
                candidate["normalized_value"]
                for candidate in result.field_candidates["billed_amount"]
            },
            {Decimal("1500.00")},
        )

    def test_different_paid_amounts_are_conflicting_and_not_selected(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9101
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            Paid Amount: $850.00
            """,
            document_type="EOB",
        )

        self.assertIsNone(result.paid_amount)
        self.assertTrue(result.review_required)
        self.assertTrue(any("paid_amount" in conflict for conflict in result.conflicts))
        conflict = next(
            item for item in result.field_conflicts
            if item["field_name"] == "paid_amount"
        )
        self.assertEqual(conflict["candidate_values"], ["$900.00", "$850.00"])
        self.assertEqual(len(conflict["candidates"]), 2)

    def test_different_billed_amounts_are_conflicting_and_not_selected(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9102
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Billed Amount: $1,600.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """,
            document_type="EOB",
        )

        self.assertIsNone(result.billed_amount)
        self.assertTrue(result.review_required)
        self.assertTrue(any(
            item["field_name"] == "billed_amount"
            for item in result.field_conflicts
        ))
        self.assertEqual(result.allowed_amount, Decimal("1200.00"))
        self.assertEqual(result.paid_amount, Decimal("900.00"))

    def test_different_service_dates_are_conflicting(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9103
            Date of Service: 2026-10-15
            Service Date: 10/16/2026
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """,
            document_type="EOB",
        )

        self.assertIsNone(result.service_date)
        self.assertTrue(result.review_required)
        self.assertTrue(any(
            item["field_name"] == "service_date"
            and item["candidate_values"] == ["2026-10-15", "10/16/2026"]
            for item in result.field_conflicts
        ))

    def test_different_claim_ids_are_conflicting(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9104
            Claim ID: CLM-9105
            Date of Service: 2026-10-15
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """,
            document_type="EOB",
        )

        self.assertIsNone(result.claim_id)
        self.assertTrue(result.review_required)
        self.assertTrue(any(
            item["field_name"] == "claim_id"
            and item["candidate_values"] == ["CLM-9104", "CLM-9105"]
            for item in result.field_conflicts
        ))

    def test_member_provider_and_allowed_amount_candidates_are_compared(self):
        result = extract_document_fields(
            """
            Member ID: MEM-9106
            Subscriber ID: MEM-9107
            Provider NPI: 1234567890
            Rendering NPI: 9876543210
            Allowed Amount: $1,200.00
            Contracted Rate: $1,250.00
            """,
            document_type="CLAIM_FORM",
        )

        self.assertIsNone(result.member_id)
        self.assertIsNone(result.provider_id)
        self.assertIsNone(result.allowed_amount)
        self.assertEqual(
            {item["field_name"] for item in result.field_conflicts},
            {"member_id", "provider_id", "allowed_amount"},
        )

    def test_multiple_diagnosis_and_procedure_codes_are_preserved(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9108
            Diagnosis Codes: J18.9, E11.9
            CPT Codes: 99213, 99214
            """,
            document_type="CLAIM_FORM",
        )

        self.assertEqual(result.diagnosis_codes, ("E11.9", "J18.9"))
        self.assertEqual(result.procedure_codes, ("99213", "99214"))
        self.assertEqual(
            {
                candidate["normalized_value"]
                for candidate in result.field_candidates["diagnosis_codes"]
            },
            {"J18.9", "E11.9"},
        )
        self.assertEqual(
            {
                candidate["normalized_value"]
                for candidate in result.field_candidates["procedure_codes"]
            },
            {"99213", "99214"},
        )
        self.assertFalse(result.field_conflicts)

    def test_identical_dates_with_different_formats_are_not_a_conflict(self):
        result = extract_document_fields(
            """
            Claim Number: CLM-9109
            Date of Service: 2026-10-15
            Service Date: 10/15/2026
            Billed Amount: $1,500.00
            Allowed Amount: $1,200.00
            Paid Amount: $900.00
            """,
            document_type="EOB",
        )

        self.assertEqual(result.service_date, "2026-10-15")
        self.assertFalse(any(
            item["field_name"] == "service_date"
            for item in result.field_conflicts
        ))
        self.assertEqual(len(result.field_candidates["service_date"]), 2)

    def test_candidate_provenance_includes_page_and_line(self):
        pages = (
            "Claim Number: CLM-9110\nDate of Service: 2026-10-15\n"
            "Billed Amount: $1,500.00\nAllowed Amount: $1,200.00\n"
            "Paid Amount: $900.00",
            "Paid Amount: $850.00",
        )
        result = extract_document_fields(
            "\n".join(pages),
            document_type="EOB",
            source_pages=pages,
        )

        conflict = next(
            item for item in result.field_conflicts
            if item["field_name"] == "paid_amount"
        )
        self.assertEqual(
            [candidate["location"] for candidate in conflict["candidates"]],
            [{"line": 5, "page": 1}, {"line": 1, "page": 2}],
        )
        self.assertTrue(all(
            candidate["source_snippet"]
            for candidate in conflict["candidates"]
        ))

    def test_extracts_u_prefixed_icd10_diagnosis_codes(self):
        text = """
        Claim ID: CLM-UCODE-01
        Date of Service: 2026-10-15
        Diagnosis Codes: U07.1, U09.9, J06.9
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        """
        result = extract_document_fields(text, document_type="EOB")

        self.assertIn("U07.1", result.diagnosis_codes)
        self.assertIn("U09.9", result.diagnosis_codes)
        self.assertIn("J06.9", result.diagnosis_codes)
        self.assertEqual(result.field_confidences["diagnosis_codes"], 0.90)

    def test_internal_provider_id_on_eob_does_not_fail_validation(self):
        text = """
        Claim ID: CLM-INT-01
        Date of Service: 2026-10-15
        Provider ID: DEMO-PROVIDER-INTERNAL
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        """
        result = extract_document_fields(text, document_type="EOB")

        self.assertEqual(result.provider_id, "DEMO-PROVIDER-INTERNAL")
        self.assertFalse(any("NPI" in err for err in result.validation_errors))
        self.assertFalse(any("NPI" in r for r in result.review_reasons))
        self.assertGreaterEqual(result.field_confidences["provider_id"], 0.80)

    def test_invalid_npi_on_claim_form_still_fails_validation(self):
        text = """
        Claim ID: CLM-CF-01
        Member ID: MEM-01
        Date of Service: 2026-10-15
        Provider ID: 12345
        Billed Amount: $1,500.00
        """
        result = extract_document_fields(text, document_type="CLAIM_FORM")

        self.assertEqual(result.provider_id, "12345")
        self.assertTrue(any("10-digit NPI" in err for err in result.validation_errors))

    def test_explicit_invalid_npi_still_fails_validation(self):
        text = """
        Claim ID: CLM-NPI-01
        Date of Service: 2026-10-15
        Provider NPI: 12345
        Billed Amount: $1,500.00
        Allowed Amount: $1,200.00
        Paid Amount: $900.00
        """
        result = extract_document_fields(text, document_type="EOB")

        self.assertTrue(any("10-digit NPI" in err for err in result.validation_errors))


if __name__ == "__main__":
    unittest.main()
