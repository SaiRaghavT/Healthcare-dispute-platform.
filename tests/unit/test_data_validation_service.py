from datetime import date
import unittest

from backend.app.modules.payer_preidr.services.data_validation_service import (
    validate_dispute_package,
    STATUS_VALID,
    STATUS_INVALID,
    STATUS_INCOMPLETE,
    STATUS_CONFLICTS_DETECTED,
    STATUS_REVIEW_REQUIRED,
)


class DataValidationServiceTests(unittest.TestCase):

    def setUp(self):
        self.dispute = {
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
                "procedureCodes": ["99213"],
            },
        }

        self.document_result = {
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {
                "claim_id": "CLM-3001",
                "member_id": "MEM-4001",
                "provider_id": "1234567890",
                "service_date": "2026-10-15",
                "billed_amount": 1500.0,
                "allowed_amount": 1200.0,
                "paid_amount": 900.0,
                "diagnosis_codes": ["E11.9", "I10"],
                "procedure_codes": ["99213"],
            },
        }

        self.reconciliation_result = {
            "status": "RECONCILED",
            "review_required": False,
            "summary": {
                "total_fields": 6,
                "matched_fields": 6,
                "mismatched_fields": 0,
            },
        }

    def test_complete_valid_package_passes_validation(self):
        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            reconciliation_result=self.reconciliation_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_VALID)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.review_required)
        self.assertEqual(result.summary["failed_rules"], 0)
        self.assertEqual(result.summary["warning_rules"], 0)
        self.assertEqual(len(result.issues), 0)

    def test_missing_mandatory_fields_marked_incomplete(self):
        self.dispute["claimId"] = ""
        self.dispute["amount"] = None

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
        )

        self.assertEqual(result.status, STATUS_INCOMPLETE)
        self.assertFalse(result.is_valid)
        self.assertTrue(result.review_required)
        self.assertGreaterEqual(result.summary["failed_rules"], 2)
        completeness_issues = result.issues_by_category["COMPLETENESS"]
        self.assertTrue(any(i["field"] == "claimId" for i in completeness_issues))
        self.assertTrue(any(i["field"] == "amount" for i in completeness_issues))

    def test_missing_document_result_yields_warning(self):
        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=None,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_REVIEW_REQUIRED)
        self.assertTrue(result.is_valid)
        self.assertTrue(result.review_required)
        self.assertEqual(result.summary["warning_rules"], 1)

    def test_invalid_date_format_detected(self):
        self.dispute["serviceDate"] = "not-a-date"

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertFalse(result.is_valid)
        format_issues = result.issues_by_category["FORMAT"]
        self.assertTrue(any(i["field"] == "serviceDate" for i in format_issues))

    def test_negative_financial_amount_detected(self):
        self.dispute["billedAmount"] = -500.0

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertFalse(result.is_valid)
        format_issues = result.issues_by_category["FORMAT"]
        self.assertTrue(any(i["field"] == "billedAmount" for i in format_issues))

    def test_chronological_inconsistency_received_before_service(self):
        self.dispute["serviceDate"] = "2026-10-25"
        self.dispute["receivedDate"] = "2026-10-20"

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertFalse(result.is_valid)
        consistency_issues = result.issues_by_category["CONSISTENCY"]
        self.assertTrue(any(i["field"] == "receivedDate" for i in consistency_issues))

    def test_financial_conflict_disputed_exceeds_billed(self):
        self.dispute["amount"] = 2500.0  # billed is 1500.0

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_CONFLICTS_DETECTED)
        self.assertFalse(result.is_valid)
        conflict_issues = result.issues_by_category["CONFLICT"]
        self.assertTrue(any(i["field"] == "amount" for i in conflict_issues))

    def test_financial_conflict_allowed_exceeds_billed(self):
        self.dispute["allowedAmount"] = 1800.0  # billed is 1500.0

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_CONFLICTS_DETECTED)
        self.assertFalse(result.is_valid)
        conflict_issues = result.issues_by_category["CONFLICT"]
        self.assertTrue(any(i["field"] == "allowedAmount" for i in conflict_issues))

    def test_cross_source_claim_id_mismatch(self):
        self.document_result["extracted_fields"]["claim_id"] = "CLM-9999"

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertFalse(result.is_valid)
        consistency_issues = result.issues_by_category["CONSISTENCY"]
        self.assertTrue(any(i["field"] == "claimId" for i in consistency_issues))

    def test_cross_source_billed_amount_discrepancy(self):
        self.document_result["extracted_fields"]["billed_amount"] = 1200.0  # dispute is 1500.0

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_CONFLICTS_DETECTED)
        self.assertFalse(result.is_valid)
        conflict_issues = result.issues_by_category["CONFLICT"]
        self.assertTrue(any(i["field"] == "billedAmount" for i in conflict_issues))

    def test_reconciliation_discrepancies_detected_as_conflict(self):
        reconciliation_with_mismatch = {
            "status": "DISCREPANCIES_FOUND",
            "review_required": True,
        }

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            reconciliation_result=reconciliation_with_mismatch,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_CONFLICTS_DETECTED)
        self.assertFalse(result.is_valid)
        conflict_issues = result.issues_by_category["CONFLICT"]
        self.assertTrue(any(i["field"] == "reconciliation" for i in conflict_issues))

    def test_rejects_non_mapping_dispute(self):
        with self.assertRaises(TypeError):
            validate_dispute_package(dispute="not-a-dict")


if __name__ == "__main__":
    unittest.main()
