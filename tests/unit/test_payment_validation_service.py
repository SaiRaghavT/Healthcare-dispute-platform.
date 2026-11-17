import json
import unittest
from decimal import Decimal

from backend.app.modules.payer_preidr.services.payment_validation_service import (
    COMPARISON_TOLERANCE,
    load_payment_validation_config,
    validate_payment,
)


class PaymentValidationServiceTests(unittest.TestCase):
    def setUp(self):
        self.dispute = {
            "amount": "100.00",
            "billedAmount": "500.00",
            "allowedAmount": "400.00",
            "paidAmount": "350.00",
            "adjustments": "20.00",
            "memberResponsibility": "50.00",
        }
        self.document = {
            "extracted_fields": {
                "billed_amount": 500.0,
                "allowed_amount": 400.0,
                "paid_amount": 350.0,
            }
        }
        self.reconciliation = {
            "status": "RECONCILED",
            "comparisons": {
                "billed_amount": {"status": "MATCH"},
                "allowed_amount": {"status": "MATCH"},
                "paid_amount": {"status": "MATCH"},
            },
        }
        self.validation = {"status": "VALID", "issues": []}

    def validate(self):
        return validate_payment(
            self.dispute,
            self.document,
            self.reconciliation,
            self.validation,
        )

    def test_validates_all_available_financial_fields(self):
        result = self.validate()

        self.assertEqual(result["status"], "PASSED")
        self.assertFalse(result["review_required"])
        self.assertEqual(
            set(result["validated_amounts"]),
            {
                "disputed_amount",
                "billed_amount",
                "allowed_amount",
                "paid_amount",
                "adjustments",
                "member_responsibility",
            },
        )
        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "MATCH")
        self.assertEqual(
            result["comparisons"]["paid_amount_vs_billed"]["evaluations"][0][
                "amount_minus_billed"
            ],
            "-150.00",
        )
        self.assertEqual(
            result["validated_amounts"]["billed_amount"]["document"]["decimal_value"],
            "500.00",
        )
        self.assertIn("PAYMENT_ADJUSTMENT_NONNEGATIVE", {
            rule["rule_id"] for rule in result["rules_evaluated"]
        })

    def test_rejects_negative_invalid_nan_and_infinite_amounts(self):
        cases = (
            ("-1.00", "NEGATIVE"),
            ("not-a-number", "INVALID_NUMBER"),
            ("NaN", "NON_FINITE"),
            ("Infinity", "NON_FINITE"),
        )
        for value, actual in cases:
            with self.subTest(value=value):
                self.dispute["paidAmount"] = value
                result = self.validate()
                issue = next(
                    issue
                    for issue in result["issues"]
                    if issue["field_name"] == "paid_amount"
                )
                self.assertEqual(result["status"], "FAILED")
                self.assertEqual(issue["actual_result"], actual)
                self.assertEqual(issue["original_values"]["dispute.paidAmount"], value)

    def test_rejects_bad_grouping_and_accepts_explicit_usd_format(self):
        self.dispute["billedAmount"] = "1,2.00"
        result = self.validate()
        self.assertTrue(
            any(
                issue["field_name"] == "billed_amount"
                and issue["actual_result"] == "INVALID_NUMBER"
                for issue in result["issues"]
            )
        )

        self.dispute["billedAmount"] = "$1,234.50"
        self.document["extracted_fields"]["billed_amount"] = "$1,234.50"
        self.dispute["amount"] = "($1.00)"
        result = self.validate()
        self.assertEqual(
            result["validated_amounts"]["billed_amount"]["dispute"]["decimal_value"],
            "1234.50",
        )
        self.assertTrue(
            any(
                issue["field_name"] == "disputed_amount"
                and issue["actual_result"] == "NEGATIVE"
                for issue in result["issues"]
            )
        )

    def test_rejects_nonfinite_float_inputs(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                self.dispute["paidAmount"] = value
                result = self.validate()
                issue = next(
                    issue
                    for issue in result["issues"]
                    if issue["field_name"] == "paid_amount"
                )
                self.assertEqual(issue["actual_result"], "NON_FINITE")
                self.assertEqual(
                    issue["original_values"]["dispute.paidAmount"],
                    str(value),
                )

    def test_missing_values_are_incomplete_not_zero_or_failed(self):
        self.dispute["paidAmount"] = None
        self.document["extracted_fields"]["paid_amount"] = None
        result = self.validate()

        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertIsNone(
            result["validated_amounts"]["paid_amount"]["dispute"]["decimal_value"]
        )
        self.assertEqual(result["comparisons"]["paid_amount"]["status"], "INCOMPLETE")
        self.assertFalse(
            any(issue["severity"] == "ERROR" for issue in result["issues"])
        )

    def test_zero_amount_is_valid(self):
        self.dispute.update(
            amount="0",
            billedAmount="0",
            allowedAmount="0",
            paidAmount="0",
            adjustments="0",
            memberResponsibility="0",
        )
        self.document["extracted_fields"].update(
            billed_amount=0,
            allowed_amount=0,
            paid_amount=0,
        )

        result = self.validate()

        self.assertEqual(result["status"], "PASSED")
        self.assertEqual(result["comparisons"]["paid_amount"]["difference"], "0.00")

    def test_comparison_uses_exact_decimal_and_one_cent_tolerance(self):
        self.dispute["billedAmount"] = Decimal("100.01")
        self.document["extracted_fields"]["billed_amount"] = Decimal("100.02")
        result = self.validate()
        self.assertEqual(COMPARISON_TOLERANCE, Decimal("0.01"))
        self.assertEqual(result["comparisons"]["billed_amount"]["difference"], "0.01")
        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "MATCH")

        self.document["billedAmount"] = "500.00"
        self.dispute["billedAmount"] = "100.01"
        self.dispute["amount"] = "50.00"
        self.dispute["allowedAmount"] = "80.00"
        self.dispute["paidAmount"] = "40.00"
        self.document["extracted_fields"]["allowed_amount"] = "80.00"
        self.document["extracted_fields"]["paid_amount"] = "40.00"
        self.document["extracted_fields"]["billed_amount"] = "100.03"
        result = self.validate()
        self.assertEqual(result["comparisons"]["billed_amount"]["difference"], "0.02")
        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "MISMATCH")
        self.assertEqual(result["status"], "REVIEW_REQUIRED")

    def test_rejects_unsupported_source_precision_without_rounding(self):
        self.dispute["billedAmount"] = Decimal("500.0001")
        self.document["extracted_fields"]["billed_amount"] = Decimal("500.0202")

        result = self.validate()

        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(
            result["validated_amounts"]["billed_amount"]["dispute"]["valid"],
            False,
        )
        self.assertEqual(
            result["validated_amounts"]["billed_amount"]["dispute"]["original_value"],
            "500.0001",
        )
        self.assertEqual(
            result["validated_amounts"]["billed_amount"]["document"]["original_value"],
            "500.0202",
        )
        self.assertTrue(
            any(
                issue["actual_result"] == "UNSUPPORTED_PRECISION"
                for issue in result["issues"]
            )
        )

        self.dispute["billedAmount"] = "500.00"
        self.document["extracted_fields"]["billed_amount"] = "500.02"
        result = self.validate()
        self.assertEqual(result["comparisons"]["billed_amount"]["difference"], "0.02")

    def test_reports_billed_allowed_and_paid_mismatches(self):
        self.document["extracted_fields"].update(
            billed_amount=510,
            allowed_amount=410,
            paid_amount=360,
        )

        result = self.validate()

        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            {
                issue["field_name"]
                for issue in result["warnings"]
                if issue["rule_id"].startswith("CROSS_SOURCE_")
            },
            {"billed_amount", "allowed_amount", "paid_amount"},
        )
        self.assertIn(
            "document_result.extracted_fields.paid_amount",
            result["comparisons"]["paid_amount"]["source_fields"],
        )

    def test_disputed_amount_greater_than_available_billed_amount_requires_review(self):
        self.dispute["amount"] = "501.00"

        result = self.validate()

        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertTrue(
            any(
                issue["rule_id"] == "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED"
                and issue["severity"] == "WARNING"
                for issue in result["warnings"]
            )
        )

    def test_adjustment_has_no_unsupported_balance_equation(self):
        self.dispute["adjustments"] = "499.99"

        result = self.validate()

        self.assertEqual(result["status"], "PASSED")
        self.assertFalse(
            any("ADJUSTMENT_EQUATION" in rule["rule_id"] for rule in result["rules_evaluated"])
        )

    def test_empty_document_extraction_is_incomplete(self):
        self.document["extracted_fields"] = {}

        result = self.validate()

        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertTrue(result["review_required"])
        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "INCOMPLETE")
        self.assertTrue(result["warnings"])

    def test_upstream_missing_amount_remains_incomplete(self):
        self.dispute["billedAmount"] = None
        self.document["extracted_fields"]["billed_amount"] = None
        self.validation["issues"] = [
            {
                "field": "billedAmount",
                "severity": "ERROR",
                "message": "Mandatory dispute field 'Billed Amount' is missing.",
            }
        ]

        result = self.validate()

        self.assertEqual(result["status"], "INCOMPLETE")
        self.assertEqual(
            result["comparisons"]["billed_amount"]["reported_upstream"][0]["status"],
            "INCOMPLETE",
        )

    def test_references_upstream_adjustment_finding(self):
        self.validation["issues"] = [
            {
                "rule_id": "completeness.dispute.adjustments",
                "field": "adjustments",
                "severity": "WARNING",
                "message": "Adjustment details require review.",
                "details": {
                    "evidence": [{"amount": Decimal("20.00"), "page": 1}],
                },
            }
        ]

        result = self.validate()

        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            result["validated_amounts"]["adjustments"]["reported_upstream"][0][
                "agent_id"
            ],
            "PY-04",
        )
        self.assertEqual(
            result["validated_amounts"]["adjustments"]["reported_upstream"][0][
                "evidence"
            ][0]["amount"],
            "20.00",
        )
        self.assertFalse(
            any(issue["field_name"] == "adjustments" for issue in result["warnings"])
        )

    def test_references_upstream_findings_without_duplicate_issue(self):
        self.reconciliation["comparisons"]["billed_amount"] = {"status": "MISMATCH"}
        self.validation["issues"] = [
            {
                "field": "billedAmount",
                "severity": "ERROR",
                "message": "Billed amount conflicts with document billed amount.",
            }
        ]
        self.document["extracted_fields"]["billed_amount"] = 510

        result = self.validate()

        comparison = result["comparisons"]["billed_amount"]
        self.assertEqual(comparison["status"], "MISMATCH_REPORTED_UPSTREAM")
        self.assertEqual(
            {finding["agent_id"] for finding in comparison["reported_upstream"]},
            {"PY-03", "PY-04"},
        )

    def test_aggregate_upstream_statuses_cannot_be_ignored(self):
        self.reconciliation["status"] = "DISCREPANCIES_FOUND"
        result = self.validate()
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertTrue(
            any(issue["rule_id"] == "UPSTREAM_PY-03_STATUS" for issue in result["warnings"])
        )

        self.reconciliation["status"] = "RECONCILED"
        self.validation.update(status="INVALID", issues=[])
        result = self.validate()
        self.assertEqual(result["status"], "FAILED")
        self.assertTrue(
            any(issue["rule_id"] == "UPSTREAM_PY-04_STATUS" for issue in result["issues"])
        )

    def test_incomplete_or_unknown_upstream_status_cannot_pass(self):
        self.validation.update(status="INCOMPLETE", issues=[])
        result = self.validate()
        self.assertEqual(result["status"], "INCOMPLETE")

        self.validation.update(status="UNRECOGNIZED", issues=[])
        result = self.validate()
        self.assertEqual(result["status"], "REVIEW_REQUIRED")

    def test_upstream_bound_finding_is_not_duplicated(self):
        self.dispute["allowedAmount"] = "600"
        self.validation["issues"] = [
            {
                "rule_id": "conflict.allowed_amount_not_above_billed",
                "field": "allowedAmount",
                "severity": "ERROR",
                "message": "Allowed amount ($600.00) exceeds billed amount ($500.00).",
            }
        ]
        self.validation.update(status="INVALID", is_valid=False)

        result = self.validate()

        self.assertEqual(
            result["comparisons"]["allowed_amount_vs_billed"]["status"],
            "REVIEW_REQUIRED_REPORTED_UPSTREAM",
        )
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertFalse(
            any(
                issue["rule_id"] == "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED"
                for issue in (*result["issues"], *result["warnings"])
            )
        )

    def test_policy_dependent_amount_relationships_require_review(self):
        cases = (
            ("disputed_amount", "501.00", "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED"),
            ("allowed_amount", "501.00", "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED"),
            ("paid_amount", "501.00", "PAYMENT_PAID_NOT_GREATER_THAN_BILLED"),
        )
        for field_name, value, rule_id in cases:
            with self.subTest(field=field_name):
                if field_name == "disputed_amount":
                    self.dispute["amount"] = value
                elif field_name == "allowed_amount":
                    self.dispute["allowedAmount"] = value
                    self.document["extracted_fields"]["allowed_amount"] = value
                else:
                    self.dispute["paidAmount"] = value
                    self.document["extracted_fields"]["paid_amount"] = value

                result = self.validate()

                self.assertEqual(result["status"], "REVIEW_REQUIRED")
                finding = next(
                    issue for issue in result["warnings"]
                    if issue["rule_id"] == rule_id
                )
                self.assertIn("policy", finding["explanation"].casefold())
                self.assertFalse(
                    any(issue["rule_id"] == rule_id for issue in result["issues"])
                )

    def test_paid_greater_than_allowed_is_policy_dependent(self):
        self.dispute["paidAmount"] = "450.00"
        self.document["extracted_fields"]["paid_amount"] = "450.00"

        result = self.validate()

        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertEqual(
            result["calculated_differences"]["allowed_minus_paid"]["evaluations"][0][
                "difference"
            ],
            "-50.00",
        )
        check = result["policy_dependent_checks"]["paid_amount_vs_allowed"]
        self.assertEqual(check["status"], "REVIEW_REQUIRED")
        self.assertTrue(
            any(
                issue["rule_id"] == "PAYMENT_PAID_NOT_GREATER_THAN_ALLOWED"
                and issue["severity"] == "WARNING"
                for issue in result["warnings"]
            )
        )

    def test_calculated_differences_are_decimal_and_do_not_impute_missing_values(self):
        result = self.validate()

        self.assertEqual(
            result["calculated_differences"]["billed_minus_allowed"]["evaluations"][0][
                "difference"
            ],
            "100.00",
        )
        self.assertEqual(
            result["calculated_differences"]["allowed_minus_paid"]["evaluations"][0][
                "difference"
            ],
            "50.00",
        )

        self.document["extracted_fields"]["allowed_amount"] = None
        result = self.validate()
        document_evaluations = (
            result["calculated_differences"]["allowed_minus_paid"]["evaluations"]
        )
        self.assertFalse(
            any(item["source"] == "document" for item in document_evaluations)
        )
        self.assertEqual(
            result["calculated_differences"]["allowed_minus_paid"]["status"],
            "PARTIAL",
        )

    def test_conflicting_document_amount_is_not_used_as_confirmed_value(self):
        conflict = {
            "field_name": "paid_amount",
            "candidate_values": ["$350.00", "$360.00"],
            "evidence": [
                {
                    "snippet": "Paid Amount: $350.00",
                    "page": 2,
                    "normalized_amount": Decimal("350.00"),
                }
            ],
            "source_document": "synthetic-eob.pdf",
        }
        self.document.update(
            review_required=True,
            field_conflicts=[conflict],
        )
        self.document["extracted_fields"]["paid_amount"] = "350.00"
        self.reconciliation.update(
            status="RECONCILED",
            review_required=False,
        )
        self.reconciliation["comparisons"]["paid_amount"] = {
            "status": "MATCH",
            "reconciliation_status": "MATCH",
            "claim_value": "350.00",
            "document_value": "350.00",
        }

        result = self.validate()

        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        comparison = result["comparisons"]["paid_amount"]
        self.assertEqual(comparison["status"], "CONFLICTING_DOCUMENT_VALUES")
        self.assertIsNone(comparison["difference"])
        document_amount = result["validated_amounts"]["paid_amount"]["document"]
        self.assertEqual(document_amount["decimal_value"], "350.00")
        self.assertEqual(document_amount["confirmation_status"], "UNRESOLVED")
        py02_finding = next(
            item for item in comparison["reported_upstream"]
            if item["agent_id"] == "PY-02"
        )
        self.assertEqual(
            py02_finding["details"]["candidate_values"],
            conflict["candidate_values"],
        )
        self.assertEqual(py02_finding["evidence"][0]["page"], 2)
        self.assertEqual(
            py02_finding["evidence"][0]["normalized_amount"],
            "350.00",
        )
        json.dumps(result, allow_nan=False)

    def test_detailed_py03_statuses_are_not_lost(self):
        cases = (
            ("MISMATCH", "REVIEW_REQUIRED", "MISMATCH_REPORTED_UPSTREAM"),
            ("MISSING_IN_CLAIM", "INCOMPLETE", "INCOMPLETE_REPORTED_UPSTREAM"),
            ("MISSING_IN_DOCUMENT", "INCOMPLETE", "INCOMPLETE_REPORTED_UPSTREAM"),
            (
                "CONFLICTING_DOCUMENT_VALUES",
                "REVIEW_REQUIRED",
                "CONFLICTING_DOCUMENT_VALUES",
            ),
            ("INVALID_VALUE", "FAILED", "INVALID_VALUE_REPORTED_UPSTREAM"),
        )
        for reconciliation_status, expected_status, expected_comparison_status in cases:
            with self.subTest(status=reconciliation_status):
                self.reconciliation["comparisons"]["paid_amount"] = {
                    "status": "NOT_AVAILABLE",
                    "reconciliation_status": reconciliation_status,
                    "claim_value": "350.00",
                    "document_value": None,
                    "explanation": f"PY-03 reports {reconciliation_status}.",
                    "evidence": [{"snippet": "Paid Amount evidence", "page": 3}],
                    "source_document": "synthetic-eob.pdf",
                }

                result = self.validate()

                self.assertEqual(result["status"], expected_status)
                self.assertEqual(
                    result["comparisons"]["paid_amount"]["status"],
                    expected_comparison_status,
                )
                finding = next(
                    item
                    for item in result["comparisons"]["paid_amount"]["reported_upstream"]
                    if item["agent_id"] == "PY-03"
                )
                self.assertEqual(
                    finding["reconciliation_status"],
                    reconciliation_status,
                )
                self.assertEqual(finding["evidence"][0]["page"], 3)
                self.assertEqual(finding["source_document"], "synthetic-eob.pdf")

    def test_multiple_adjustment_values_are_not_silently_summed(self):
        self.dispute["adjustments"] = ["10.00", "20.00"]

        result = self.validate()

        adjustment = result["validated_amounts"]["adjustments"]["dispute"]
        self.assertFalse(adjustment["valid"])
        self.assertIsNone(adjustment["decimal_value"])
        self.assertEqual(adjustment["original_value"], "['10.00', '20.00']")
        self.assertTrue(
            any(
                issue["field_name"] == "adjustments"
                and issue["actual_result"] == "INVALID_NUMBER"
                for issue in result["issues"]
            )
        )

    def test_comparison_tolerance_is_configurable_without_float_rounding(self):
        self.dispute["billedAmount"] = "500.01"
        self.document["extracted_fields"]["billed_amount"] = "500.00"

        result = validate_payment(
            self.dispute,
            self.document,
            self.reconciliation,
            self.validation,
            config={"comparison_tolerance": "0.02"},
        )

        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "MATCH")
        self.assertEqual(result["comparisons"]["billed_amount"]["tolerance"], "0.02")

    def test_configured_payer_policy_resolves_paid_greater_than_allowed(self):
        self.dispute["paidAmount"] = "450.00"
        self.document["extracted_fields"]["paid_amount"] = "450.00"
        self.reconciliation["comparisons"]["paid_amount"]["status"] = "MATCH"

        review_result = self.validate()
        self.assertEqual(review_result["status"], "REVIEW_REQUIRED")
        self.assertFalse(
            review_result["policy_dependent_checks"]["paid_amount_vs_allowed"][
                "policy_defined"
            ]
        )

        prohibited_result = validate_payment(
            self.dispute,
            self.document,
            self.reconciliation,
            self.validation,
            config={"paid_must_not_exceed_allowed": True},
        )
        self.assertEqual(prohibited_result["status"], "FAILED")
        self.assertEqual(
            prohibited_result["policy_dependent_checks"]["paid_amount_vs_allowed"][
                "status"
            ],
            "FAILED",
        )

        allowed_result = validate_payment(
            self.dispute,
            self.document,
            self.reconciliation,
            self.validation,
            config={"paid_must_not_exceed_allowed": False},
        )
        self.assertEqual(allowed_result["status"], "PASSED")
        self.assertEqual(
            allowed_result["policy_dependent_checks"]["paid_amount_vs_allowed"][
                "status"
            ],
            "PASSED",
        )

    def test_document_adjustment_amount_is_compared_only_when_both_exist(self):
        self.document["extracted_fields"]["adjustment_amount"] = "20.00"

        matching = self.validate()
        self.assertEqual(matching["adjustment_comparison"]["status"], "MATCH")

        self.document["extracted_fields"]["adjustment_amount"] = "25.00"
        mismatching = self.validate()
        self.assertEqual(mismatching["adjustment_comparison"]["status"], "MISMATCH")
        self.assertEqual(mismatching["adjustment_comparison"]["difference"], "5.00")
        self.assertIn(
            "CROSS_SOURCE_ADJUSTMENTS_MATCH",
            {rule["rule_id"] for rule in mismatching["rules_evaluated"]},
        )

    def test_carc_rarc_values_and_provenance_are_preserved_without_interpretation(self):
        self.document["extracted_fields"].update(
            {"carc_codes": ["45"], "rarc_codes": ["N1"]}
        )
        self.document["source_references"] = [
            {"field_name": "carc_codes", "document_id": "doc-1", "page_number": 2},
            {"field_name": "rarc_codes", "document_id": "doc-1", "page_number": 2},
        ]

        result = self.validate()

        self.assertEqual(result["reason_codes"]["CARC"]["codes"], ["45"])
        self.assertEqual(result["reason_codes"]["RARC"]["codes"], ["N1"])
        self.assertEqual(
            result["reason_codes"]["CARC"]["source_references"][0]["page_number"],
            2,
        )
        self.assertEqual(
            result["reason_codes"]["CARC"]["interpretation"],
            "NOT_PERFORMED",
        )

    def test_payment_rule_configuration_is_validated(self):
        self.assertEqual(
            load_payment_validation_config('{"comparison_tolerance":"0.02"}')[
                "comparison_tolerance"
            ],
            Decimal("0.02"),
        )
        for raw in (
            "{not-json",
            '{"comparison_tolerance":"-0.01"}',
            '{"unexpected":true}',
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    load_payment_validation_config(raw)


if __name__ == "__main__":
    unittest.main()
