from datetime import date
from collections import Counter
import unittest

from backend.app.modules.payer_preidr.services.data_validation_service import (
    load_code_reference_data,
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
        outcomes = Counter(result.rule_results)
        self.assertEqual(outcomes["PASSED"], result.summary["passed_rules"])
        self.assertEqual(outcomes["SKIPPED"], result.summary["skipped_rules"])
        self.assertEqual(
            result.summary["total_rules_including_skipped"],
            len(result.rule_results),
        )
        self.assertEqual(
            {detail["outcome"] for detail in result.rule_details},
            {"PASSED", "SKIPPED"},
        )
        rule_ids = [detail["rule_id"] for detail in result.rule_details]
        self.assertEqual(len(rule_ids), len(set(rule_ids)))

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

    def test_invalid_reconciliation_status_remains_invalid(self):
        self.reconciliation_result["status"] = "INVALID_DATA"

        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            reconciliation_result=self.reconciliation_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertFalse(result.is_valid)
        self.assertTrue(result.review_required)
        issue = next(
            issue for issue in result.issues
            if issue.rule_id == "conflict.reconciliation_acceptable"
        )
        self.assertEqual(issue.severity, "ERROR")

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

    def test_rejects_non_text_dispute_identifiers(self):
        for field, value in (
            ("claimId", 123),
            ("provider", {"name": "Apex"}),
            ("member", 42),
        ):
            with self.subTest(field=field):
                result = validate_dispute_package(
                    {**self.dispute, field: value},
                    self.document_result,
                    clock=date(2026, 11, 1),
                )
                self.assertEqual(result.status, STATUS_INVALID)
                self.assertTrue(
                    any(
                        issue.rule_id == f"format.text.{field}"
                        for issue in result.issues
                    )
                )

    def test_rejects_invalid_document_financial_and_date_values(self):
        cases = (
            ("billed_amount", "-1.00", "format.document.amount.billed_amount"),
            ("billed_amount", "500.001", "format.document.amount.billed_amount"),
            ("service_date", "2026-02-30", "format.document.date.service_date"),
        )
        for field, value, rule_id in cases:
            with self.subTest(field=field, value=value):
                document_result = {
                    **self.document_result,
                    "extracted_fields": {
                        **self.document_result["extracted_fields"],
                        field: value,
                    },
                }
                result = validate_dispute_package(
                    self.dispute,
                    document_result,
                    clock=date(2026, 11, 1),
                )
                self.assertEqual(result.status, STATUS_INVALID)
                self.assertTrue(any(issue.rule_id == rule_id for issue in result.issues))

    def test_accepts_valid_u07_1_diagnosis_code(self):
        dispute = {
            **self.dispute,
            "claim": {"diagnosisCodes": ["U07.1"], "procedureCodes": ["99213"]},
        }

        result = validate_dispute_package(
            dispute,
            self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_VALID)
        self.assertFalse(
            any(
                issue.rule_id.startswith("format.diagnosis_code.")
                for issue in result.issues
            )
        )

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

    def test_financial_amount_format_and_rule_counters(self):
        for value in ("1,2.00", "500.001", "€500.00"):
            self.dispute["billedAmount"] = value
            result = validate_dispute_package(
                dispute=self.dispute,
                document_result=self.document_result,
                clock=date(2026, 11, 1),
            )
            self.assertTrue(
                any(
                    issue.field == "billedAmount"
                    and issue.category == "FORMAT"
                    for issue in result.issues
                )
            )

        self.dispute["billedAmount"] = "1500.001"
        self.document_result["review_required"] = True
        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )
        counts = result.summary
        self.assertEqual(
            counts["evaluated_rules"],
            counts["passed_rules"] + counts["failed_rules"] + counts["warning_rules"],
        )
        self.assertEqual(
            counts["total_rules_checked"],
            counts["evaluated_rules"],
        )
        self.assertGreater(counts["skipped_rules"], 0)
        self.assertEqual(
            counts["total_rules_including_skipped"],
            len(result.rule_results),
        )
        for outcome in ("PASSED", "FAILED", "WARNING", "SKIPPED"):
            self.assertEqual(counts[f"{outcome.lower()}_rules"], result.rule_results.count(outcome))
        self.assertEqual(
            {detail["outcome"] for detail in result.rule_details},
            {"PASSED", "FAILED", "WARNING", "SKIPPED"},
        )
        self.assertEqual(counts["evaluated_rules"], len(result.rule_results) - counts["skipped_rules"])

    def test_rule_identifiers_are_stable_across_outcomes(self):
        baseline = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )
        invalid_dispute = {**self.dispute, "claimId": ""}
        changed = validate_dispute_package(
            dispute=invalid_dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        baseline_rules = {item["rule_id"]: item["outcome"] for item in baseline.rule_details}
        changed_rules = {item["rule_id"]: item["outcome"] for item in changed.rule_details}
        self.assertEqual(
            baseline_rules["completeness.dispute.claimId"],
            "PASSED",
        )
        self.assertEqual(
            changed_rules["completeness.dispute.claimId"],
            "FAILED",
        )

    def test_missing_and_optional_fields_count_as_failed_and_skipped(self):
        self.dispute["amount"] = None
        self.dispute["adjustments"] = None
        result = validate_dispute_package(
            dispute=self.dispute,
            document_result=self.document_result,
            clock=date(2026, 11, 1),
        )

        self.assertGreaterEqual(result.summary["failed_rules"], 1)
        self.assertGreater(result.summary["skipped_rules"], 0)
        self.assertNotEqual(
            result.summary["total_rules_checked"],
            result.summary["total_rules_including_skipped"],
        )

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

    def test_unknown_reconciliation_status_requires_review(self):
        result = validate_dispute_package(
            self.dispute,
            self.document_result,
            {"status": "UNRECOGNIZED_STATUS"},
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_REVIEW_REQUIRED)
        self.assertTrue(result.review_required)
        self.assertTrue(
            any(
                issue.rule_id == "conflict.reconciliation_acceptable"
                for issue in result.issues
            )
        )

    def test_reconciled_review_flag_is_not_cleared(self):
        result = validate_dispute_package(
            self.dispute,
            self.document_result,
            {"status": "RECONCILED", "review_required": True},
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_REVIEW_REQUIRED)
        self.assertTrue(result.is_valid)
        self.assertTrue(result.review_required)
        issue = next(
            issue for issue in result.issues
            if issue.rule_id == "conflict.reconciliation_acceptable"
        )
        self.assertEqual(issue.severity, "WARNING")

    def test_detailed_reconciliation_outcomes_are_preserved(self):
        cases = (
            ("MATCH", "PASSED", False),
            ("MISMATCH", "FAILED", True),
            ("MISSING_IN_CLAIM", "WARNING", True),
            ("MISSING_IN_DOCUMENT", "WARNING", True),
            ("CONFLICTING_DOCUMENT_VALUES", "WARNING", True),
            ("INVALID_VALUE", "FAILED", True),
            ("NOT_COMPARABLE", "SKIPPED", False),
        )
        for outcome, rule_outcome, expect_issue in cases:
            with self.subTest(outcome=outcome):
                comparison = {
                    "status": outcome,
                    "reconciliation_status": outcome,
                    "claim_value": "900.00",
                    "document_value": None,
                    "explanation": f"PY-03 explanation for {outcome}.",
                    "evidence": [{"snippet": "Paid Amount: $900.00", "page": 2}],
                    "source_document": "synthetic-eob.pdf",
                    "document_candidates": ["$900.00", "$1,000.00"],
                }
                result = validate_dispute_package(
                    self.dispute,
                    self.document_result,
                    {
                        "status": "RECONCILED",
                        "review_required": False,
                        "comparisons": {"paid_amount": comparison},
                    },
                    clock=date(2026, 11, 1),
                )

                details = {
                    item["rule_id"]: item["outcome"]
                    for item in result.rule_details
                }
                self.assertEqual(
                    details["conflict.reconciliation.field.paid_amount"],
                    rule_outcome,
                )
                self.assertEqual(result.review_required, expect_issue)
                field_issues = [
                    issue for issue in result.issues
                    if issue.rule_id == "conflict.reconciliation.field.paid_amount"
                ]
                self.assertEqual(bool(field_issues), expect_issue)
                if field_issues:
                    self.assertEqual(field_issues[0].details, comparison)
                    self.assertEqual(
                        field_issues[0].document_value,
                        comparison["document_value"],
                    )

    def test_conflicted_document_scalar_is_not_recorded_as_a_match(self):
        reconciliation = {
            "status": "DOCUMENT_REVIEW_REQUIRED",
            "review_required": True,
            "comparisons": {
                "billed_amount": {
                    "status": "NOT_AVAILABLE",
                    "reconciliation_status": "CONFLICTING_DOCUMENT_VALUES",
                    "claim_value": "1500.00",
                    "document_value": None,
                    "document_candidates": ["$1,500.00", "$1,600.00"],
                },
            },
        }

        result = validate_dispute_package(
            self.dispute,
            self.document_result,
            reconciliation,
            clock=date(2026, 11, 1),
        )

        outcomes = {
            item["rule_id"]: item["outcome"]
            for item in result.rule_details
        }
        self.assertEqual(
            outcomes["conflict.billed_amount_matches_document"],
            "SKIPPED",
        )
        self.assertFalse(
            any(
                issue.rule_id == "conflict.billed_amount_matches_document"
                for issue in result.issues
            )
        )
        finding = next(
            issue for issue in result.issues
            if issue.rule_id == "conflict.reconciliation.field.billed_amount"
        )
        self.assertEqual(
            finding.details["document_candidates"],
            ["$1,500.00", "$1,600.00"],
        )

    def test_malformed_nested_claim_and_code_values_are_invalid(self):
        cases = (
            (
                {"claim": "not-an-object"},
                "format.claim.mapping",
            ),
            (
                {"claim": {"diagnosisCodes": "E11.9"}},
                "format.diagnosis_codes.entries",
            ),
            (
                {"claim": {"procedureCodes": 99213}},
                "format.procedure_codes.entries",
            ),
        )
        for update, rule_id in cases:
            with self.subTest(rule_id=rule_id):
                dispute = {**self.dispute, **update}
                result = validate_dispute_package(
                    dispute,
                    self.document_result,
                    clock=date(2026, 11, 1),
                )

                self.assertEqual(result.status, STATUS_INVALID)
                self.assertTrue(any(issue.rule_id == rule_id for issue in result.issues))

    def test_document_code_formats_are_validated_when_present(self):
        document_result = {
            **self.document_result,
            "extracted_fields": {
                **self.document_result["extracted_fields"],
                "diagnosis_codes": ["not-a-code"],
                "procedure_codes": ["not-a-code"],
            },
        }

        result = validate_dispute_package(
            self.dispute,
            document_result,
            clock=date(2026, 11, 1),
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertTrue(
            any(
                issue.rule_id == "format.document.diagnosis_code.0"
                for issue in result.issues
            )
        )
        self.assertTrue(
            any(
                issue.rule_id == "format.document.procedure_code.0"
                and issue.severity == "WARNING"
                for issue in result.issues
            )
        )

    def test_carc_rarc_are_format_checked_without_invented_descriptions(self):
        document_result = {
            **self.document_result,
            "extracted_fields": {
                **self.document_result["extracted_fields"],
                "carc_codes": ["45"],
                "rarc_codes": ["N1"],
            },
        }

        result = validate_dispute_package(
            self.dispute,
            document_result,
            clock=date(2026, 11, 1),
            code_reference_data={},
        )

        self.assertEqual(result.status, STATUS_VALID)
        self.assertEqual(
            result.code_reference_status["CARC"]["codes"],
            [{"code": "45", "status": "NOT_CONFIGURED"}],
        )
        self.assertEqual(
            result.code_reference_status["RARC"]["codes"],
            [{"code": "N1", "status": "NOT_CONFIGURED"}],
        )
        self.assertFalse(
            any("description" in issue.message.casefold() for issue in result.issues)
        )

    def test_configured_carc_rarc_references_are_checked_but_not_authoritative(self):
        document_result = {
            **self.document_result,
            "extracted_fields": {
                **self.document_result["extracted_fields"],
                "carc_codes": ["45", "97"],
                "rarc_codes": ["N1"],
            },
        }

        result = validate_dispute_package(
            self.dispute,
            document_result,
            clock=date(2026, 11, 1),
            code_reference_data={
                "CARC": frozenset({"45"}),
                "RARC": frozenset({"N1"}),
            },
        )

        self.assertEqual(result.status, STATUS_REVIEW_REQUIRED)
        self.assertEqual(
            result.code_reference_status["CARC"]["codes"],
            [
                {"code": "45", "status": "REFERENCE_MATCH"},
                {"code": "97", "status": "NOT_IN_CONFIGURED_REFERENCE"},
            ],
        )
        self.assertTrue(
            any(
                issue.rule_id == "format.document.carc.1"
                and issue.severity == "WARNING"
                for issue in result.issues
            )
        )

    def test_carc_rarc_malformed_values_are_rejected(self):
        document_result = {
            **self.document_result,
            "extracted_fields": {
                **self.document_result["extracted_fields"],
                "carc_codes": ["45A"],
                "rarc_codes": ["!"],
            },
        }

        result = validate_dispute_package(
            self.dispute,
            document_result,
            clock=date(2026, 11, 1),
            code_reference_data={},
        )

        self.assertEqual(result.status, STATUS_INVALID)
        self.assertEqual(
            result.code_reference_status["CARC"]["codes"][0]["status"],
            "INVALID_FORMAT",
        )
        self.assertEqual(
            result.code_reference_status["RARC"]["codes"][0]["status"],
            "INVALID_FORMAT",
        )

    def test_code_reference_configuration_is_validated(self):
        self.assertEqual(
            load_code_reference_data('{"CARC":["45"],"RARC":["N1"]}'),
            {"CARC": frozenset({"45"}), "RARC": frozenset({"N1"})},
        )
        for raw in (
            "{not-json",
            '{"CARC":"45"}',
            '{"UNSUPPORTED":["45"]}',
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    load_code_reference_data(raw)

    def test_rejects_non_mapping_dispute(self):
        with self.assertRaises(TypeError):
            validate_dispute_package(dispute="not-a-dict")


if __name__ == "__main__":
    unittest.main()
