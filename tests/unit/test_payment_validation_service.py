import unittest
from decimal import Decimal

from backend.app.modules.payer_preidr.services.payment_validation_service import (
    COMPARISON_TOLERANCE,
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
            "500.0",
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
        self.assertEqual(result["comparisons"]["paid_amount"]["difference"], "0")

    def test_comparison_uses_exact_decimal_and_one_cent_tolerance(self):
        self.document["extracted_fields"]["billed_amount"] = 500.01
        result = self.validate()
        self.assertEqual(COMPARISON_TOLERANCE, Decimal("0.01"))
        self.assertEqual(result["comparisons"]["billed_amount"]["difference"], "0.01")
        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "MATCH")

        self.document["extracted_fields"]["billed_amount"] = 500.02
        result = self.validate()
        self.assertEqual(result["comparisons"]["billed_amount"]["difference"], "0.02")
        self.assertEqual(result["comparisons"]["billed_amount"]["status"], "MISMATCH")
        self.assertEqual(result["status"], "REVIEW_REQUIRED")

    def test_preserves_unrounded_source_values(self):
        self.dispute["billedAmount"] = Decimal("500.0001")
        self.document["extracted_fields"]["billed_amount"] = Decimal("500.0202")

        result = self.validate()

        comparison = result["comparisons"]["billed_amount"]
        self.assertEqual(comparison["difference"], "0.0201")
        self.assertEqual(
            comparison["original_values"]["dispute.billedAmount"],
            "500.0001",
        )
        self.assertEqual(
            comparison["original_values"][
                "document_result.extracted_fields.billed_amount"
            ],
            "500.0202",
        )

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

    def test_disputed_amount_greater_than_available_billed_amount_fails(self):
        self.dispute["amount"] = "501.00"

        result = self.validate()

        self.assertEqual(result["status"], "FAILED")
        self.assertTrue(
            any(
                issue["rule_id"] == "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED"
                for issue in result["issues"]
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
                "field": "adjustments",
                "severity": "WARNING",
                "message": "Adjustment details require review.",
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
        self.assertFalse(
            any(issue["rule_id"] == "CROSS_SOURCE_BILLED_AMOUNT_MATCH" for issue in result["warnings"])
        )
        self.assertEqual(result["status"], "FAILED")

    def test_upstream_bound_finding_is_not_duplicated(self):
        self.dispute["allowedAmount"] = "600"
        self.validation["issues"] = [
            {
                "field": "allowedAmount",
                "severity": "ERROR",
                "message": "Allowed amount ($600.00) exceeds billed amount ($500.00).",
            }
        ]

        result = self.validate()

        self.assertEqual(
            result["comparisons"]["allowed_amount_vs_billed"]["status"],
            "FAILED_REPORTED_UPSTREAM",
        )
        self.assertFalse(
            any(
                issue["rule_id"] == "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED"
                for issue in result["issues"]
            )
        )


if __name__ == "__main__":
    unittest.main()
