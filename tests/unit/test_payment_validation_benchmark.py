import json
import unittest
from decimal import Decimal
from time import perf_counter

from backend.app.modules.payer_preidr.agents.payment_validation_agent import (
    PaymentValidationAgent,
)
from backend.app.modules.payer_preidr.graph.payment_validation_graph import (
    payment_validation_graph,
)
from backend.app.modules.payer_preidr.services.payment_validation_service import (
    validate_payment,
)


_OUTCOMES = ("PASSED", "INCOMPLETE", "FAILED", "REVIEW_REQUIRED")
_DISPUTE_FIELDS = (
    ("disputed_amount", "dispute.amount"),
    ("billed_amount", "dispute.billedAmount"),
    ("allowed_amount", "dispute.allowedAmount"),
    ("paid_amount", "dispute.paidAmount"),
    ("adjustments", "dispute.adjustments"),
    ("member_responsibility", "dispute.memberResponsibility"),
)
_DOCUMENT_FIELDS = (
    ("billed_amount", "document_result.extracted_fields.billed_amount"),
    ("allowed_amount", "document_result.extracted_fields.allowed_amount"),
    ("paid_amount", "document_result.extracted_fields.paid_amount"),
)
_SOURCE_FIELDS = tuple(
    source_field for _, source_field in (*_DISPUTE_FIELDS, *_DOCUMENT_FIELDS)
)
_CROSS_SOURCE_RULES = {
    "billed_amount": "CROSS_SOURCE_BILLED_AMOUNT_MATCH",
    "allowed_amount": "CROSS_SOURCE_ALLOWED_AMOUNT_MATCH",
    "paid_amount": "CROSS_SOURCE_PAID_AMOUNT_MATCH",
}
_BOUND_RULES = {
    "disputed_amount_vs_billed": "PAYMENT_DISPUTED_NOT_GREATER_THAN_BILLED",
    "allowed_amount_vs_billed": "PAYMENT_ALLOWED_NOT_GREATER_THAN_BILLED",
    "paid_amount_vs_billed": "PAYMENT_PAID_NOT_GREATER_THAN_BILLED",
}
def _case(
    case_id,
    *,
    expected_status="PASSED",
    dispute_overrides=None,
    extracted_overrides=None,
    reconciliation_overrides=None,
    validation_overrides=None,
    expected_invalid_sources=(),
    expected_missing_sources=(),
    expected_rule_violations=(),
    expected_calculations=None,
):
    dispute = {
        "amount": "100.00",
        "billedAmount": "500.00",
        "allowedAmount": "400.00",
        "paidAmount": "350.00",
        "adjustments": "20.00",
        "memberResponsibility": "50.00",
    }
    dispute.update(dispute_overrides or {})
    extracted_fields = {
        "billed_amount": "500.00",
        "allowed_amount": "400.00",
        "paid_amount": "350.00",
    }
    extracted_fields.update(extracted_overrides or {})
    reconciliation_result = {
        "status": "RECONCILED",
        "comparisons": {
            "billed_amount": {"status": "MATCH"},
            "allowed_amount": {"status": "MATCH"},
            "paid_amount": {"status": "MATCH"},
        },
    }
    if reconciliation_overrides:
        reconciliation_result.update(reconciliation_overrides)
        if "comparisons" in reconciliation_overrides:
            reconciliation_result["comparisons"] = {
                **{
                    "billed_amount": {"status": "MATCH"},
                    "allowed_amount": {"status": "MATCH"},
                    "paid_amount": {"status": "MATCH"},
                },
                **reconciliation_overrides["comparisons"],
            }
    validation_result = {"status": "VALID", "issues": []}
    validation_result.update(validation_overrides or {})
    return {
        "case_id": case_id,
        "dispute": dispute,
        "document_result": {"extracted_fields": extracted_fields},
        "reconciliation_result": reconciliation_result,
        "validation_result": validation_result,
        "expected_status": expected_status,
        "expected_invalid_sources": set(expected_invalid_sources),
        "expected_missing_sources": set(expected_missing_sources),
        "expected_rule_violations": set(expected_rule_violations),
        "expected_calculations": expected_calculations or {},
    }


def _benchmark_cases():
    return (
        _case(
            "matching_claim_and_document_amounts",
            expected_calculations={
                "billed_amount": {"status": "MATCH", "difference": "0.00"},
                "allowed_amount": {"status": "MATCH", "difference": "0.00"},
                "paid_amount": {"status": "MATCH", "difference": "0.00"},
                "disputed_amount_vs_billed": {
                    "status": "PASSED",
                    "amount_minus_billed": ["-400.00"],
                },
                "allowed_amount_vs_billed": {
                    "status": "PASSED",
                    "amount_minus_billed": ["-100.00", "-100.00"],
                },
                "paid_amount_vs_billed": {
                    "status": "PASSED",
                    "amount_minus_billed": ["-150.00", "-150.00"],
                },
            },
        ),
        _case(
            "paid_lower_than_allowed",
            dispute_overrides={"paidAmount": "250.00"},
            extracted_overrides={"paid_amount": "250.00"},
            expected_calculations={
                "paid_amount_vs_billed": {
                    "status": "PASSED",
                    "amount_minus_billed": ["-250.00", "-250.00"],
                },
            },
        ),
        _case(
            "paid_greater_than_allowed_but_below_billed",
            expected_status="REVIEW_REQUIRED",
            dispute_overrides={"paidAmount": "450.00"},
            extracted_overrides={"paid_amount": "450.00"},
            expected_calculations={
                "paid_amount_vs_billed": {
                    "status": "PASSED",
                    "amount_minus_billed": ["-50.00", "-50.00"],
                },
            },
        ),
        _case(
            "zero_paid_amount",
            dispute_overrides={"paidAmount": "0.00"},
            extracted_overrides={"paid_amount": "0.00"},
        ),
        _case(
            "zero_allowed_amount_with_positive_paid",
            expected_status="REVIEW_REQUIRED",
            dispute_overrides={"allowedAmount": "0.00"},
            extracted_overrides={"allowed_amount": "0.00"},
        ),
        _case(
            "all_zero_financial_values",
            dispute_overrides={
                "amount": "0.00",
                "billedAmount": "0.00",
                "allowedAmount": "0.00",
                "paidAmount": "0.00",
                "adjustments": "0.00",
                "memberResponsibility": "0.00",
            },
            extracted_overrides={
                "billed_amount": "0.00",
                "allowed_amount": "0.00",
                "paid_amount": "0.00",
            },
        ),
        _case(
            "negative_paid_amount_in_both_sources",
            dispute_overrides={"paidAmount": "-0.01"},
            extracted_overrides={"paid_amount": "-0.01"},
            expected_status="FAILED",
            expected_invalid_sources={
                "dispute.paidAmount",
                "document_result.extracted_fields.paid_amount",
            },
            expected_rule_violations={"PAYMENT_AMOUNT_FINITE_NONNEGATIVE"},
        ),
        _case(
            "negative_allowed_amount_in_both_sources",
            dispute_overrides={"allowedAmount": "-1.00"},
            extracted_overrides={"allowed_amount": "-1.00"},
            expected_status="FAILED",
            expected_invalid_sources={
                "dispute.allowedAmount",
                "document_result.extracted_fields.allowed_amount",
            },
            expected_rule_violations={"PAYMENT_AMOUNT_FINITE_NONNEGATIVE"},
        ),
        _case(
            "negative_billed_amount_in_both_sources",
            dispute_overrides={"billedAmount": "-1.00"},
            extracted_overrides={"billed_amount": "-1.00"},
            expected_status="FAILED",
            expected_invalid_sources={
                "dispute.billedAmount",
                "document_result.extracted_fields.billed_amount",
            },
            expected_rule_violations={
                "PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                "PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE",
            },
        ),
        _case(
            "negative_disputed_amount",
            dispute_overrides={"amount": "-1.00"},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.amount"},
            expected_rule_violations={
                "PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                "PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE",
            },
        ),
        _case(
            "missing_paid_amount_in_both_sources",
            dispute_overrides={"paidAmount": None},
            extracted_overrides={"paid_amount": None},
            expected_status="INCOMPLETE",
            expected_missing_sources={
                "dispute.paidAmount",
                "document_result.extracted_fields.paid_amount",
            },
        ),
        _case(
            "dispute_paid_amount_missing",
            dispute_overrides={"paidAmount": ""},
            expected_status="INCOMPLETE",
            expected_missing_sources={"dispute.paidAmount"},
            expected_rule_violations={"CROSS_SOURCE_PAID_AMOUNT_AVAILABLE"},
        ),
        _case(
            "disputed_amount_missing",
            dispute_overrides={"amount": None},
            expected_status="INCOMPLETE",
            expected_missing_sources={"dispute.amount"},
            expected_rule_violations={"PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE"},
        ),
        _case(
            "empty_document_payment_extraction",
            extracted_overrides={
                "billed_amount": None,
                "allowed_amount": "",
                "paid_amount": None,
            },
            expected_status="INCOMPLETE",
            expected_missing_sources={
                "document_result.extracted_fields.billed_amount",
                "document_result.extracted_fields.allowed_amount",
                "document_result.extracted_fields.paid_amount",
            },
            expected_rule_violations={
                "CROSS_SOURCE_BILLED_AMOUNT_AVAILABLE",
                "CROSS_SOURCE_ALLOWED_AMOUNT_AVAILABLE",
                "CROSS_SOURCE_PAID_AMOUNT_AVAILABLE",
            },
        ),
        _case(
            "malformed_dispute_paid_amount",
            dispute_overrides={"paidAmount": "not-money"},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.paidAmount"},
            expected_rule_violations={"PAYMENT_AMOUNT_FINITE_NONNEGATIVE"},
        ),
        _case(
            "malformed_document_paid_amount",
            extracted_overrides={"paid_amount": "$1,2.00"},
            expected_status="FAILED",
            expected_invalid_sources={
                "document_result.extracted_fields.paid_amount",
            },
            expected_rule_violations={"PAYMENT_AMOUNT_FINITE_NONNEGATIVE"},
        ),
        _case(
            "boolean_is_not_a_payment_amount",
            dispute_overrides={"paidAmount": True},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.paidAmount"},
            expected_rule_violations={"PAYMENT_AMOUNT_FINITE_NONNEGATIVE"},
        ),
        _case(
            "unsupported_decimal_precision",
            dispute_overrides={"billedAmount": Decimal("500.001")},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.billedAmount"},
            expected_rule_violations={
                "PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                "PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE",
            },
        ),
        _case(
            "equivalent_usd_representations",
            dispute_overrides={
                "billedAmount": "$1,234.50",
                "allowedAmount": "1,000.00",
                "paidAmount": "900",
            },
            extracted_overrides={
                "billed_amount": Decimal("1234.50"),
                "allowed_amount": "$1,000.00",
                "paid_amount": "900.00",
            },
            expected_calculations={
                "billed_amount": {"status": "MATCH", "difference": "0.00"},
                "allowed_amount": {"status": "MATCH", "difference": "0.00"},
                "paid_amount": {"status": "MATCH", "difference": "0.00"},
            },
        ),
        _case(
            "maximum_supported_amount",
            dispute_overrides={
                "amount": "999999999999.99",
                "billedAmount": "999999999999.99",
                "allowedAmount": "999999999999.99",
                "paidAmount": "999999999999.99",
            },
            extracted_overrides={
                "billed_amount": "999999999999.99",
                "allowed_amount": "999999999999.99",
                "paid_amount": "999999999999.99",
            },
        ),
        _case(
            "amount_exceeds_supported_range",
            dispute_overrides={"billedAmount": "1000000000000.00"},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.billedAmount"},
            expected_rule_violations={
                "PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                "PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE",
            },
        ),
        _case(
            "one_cent_cross_source_boundary",
            extracted_overrides={"billed_amount": "500.01"},
            expected_calculations={
                "billed_amount": {"status": "MATCH", "difference": "0.01"},
            },
        ),
        _case(
            "two_cent_cross_source_difference",
            extracted_overrides={"billed_amount": "500.02"},
            expected_status="REVIEW_REQUIRED",
            expected_rule_violations={"CROSS_SOURCE_BILLED_AMOUNT_MATCH"},
            expected_calculations={
                "billed_amount": {"status": "MISMATCH", "difference": "0.02"},
            },
        ),
        _case(
            "three_cross_source_payment_discrepancies",
            extracted_overrides={
                "billed_amount": "510.00",
                "allowed_amount": "410.00",
                "paid_amount": "360.00",
            },
            expected_status="REVIEW_REQUIRED",
            expected_rule_violations={
                "CROSS_SOURCE_BILLED_AMOUNT_MATCH",
                "CROSS_SOURCE_ALLOWED_AMOUNT_MATCH",
                "CROSS_SOURCE_PAID_AMOUNT_MATCH",
            },
            expected_calculations={
                "billed_amount": {"status": "MISMATCH", "difference": "10.00"},
                "allowed_amount": {"status": "MISMATCH", "difference": "10.00"},
                "paid_amount": {"status": "MISMATCH", "difference": "10.00"},
            },
        ),
        _case(
            "disputed_amount_exceeds_billed",
            dispute_overrides={"amount": "501.00"},
            expected_status="REVIEW_REQUIRED",
            expected_calculations={
                "disputed_amount_vs_billed": {
                    "status": "REVIEW_REQUIRED",
                    "amount_minus_billed": ["1.00"],
                },
            },
        ),
        _case(
            "allowed_amount_exceeds_billed",
            dispute_overrides={"allowedAmount": "501.00"},
            extracted_overrides={"allowed_amount": "501.00"},
            expected_status="REVIEW_REQUIRED",
            expected_calculations={
                "allowed_amount_vs_billed": {
                    "status": "REVIEW_REQUIRED",
                    "amount_minus_billed": ["1.00", "1.00"],
                },
            },
        ),
        _case(
            "paid_amount_exceeds_billed",
            dispute_overrides={"paidAmount": "501.00"},
            extracted_overrides={"paid_amount": "501.00"},
            expected_status="REVIEW_REQUIRED",
            expected_calculations={
                "paid_amount_vs_billed": {
                    "status": "REVIEW_REQUIRED",
                    "amount_minus_billed": ["1.00", "1.00"],
                },
            },
        ),
        _case(
            "negative_adjustments",
            dispute_overrides={"adjustments": "-1.00"},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.adjustments"},
            expected_rule_violations={
                "PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                "PAYMENT_ADJUSTMENT_NONNEGATIVE",
            },
        ),
        _case(
            "negative_member_responsibility",
            dispute_overrides={"memberResponsibility": "-1.00"},
            expected_status="FAILED",
            expected_invalid_sources={"dispute.memberResponsibility"},
            expected_rule_violations={
                "PAYMENT_AMOUNT_FINITE_NONNEGATIVE",
                "PAYMENT_MEMBER_RESPONSIBILITY_NONNEGATIVE",
            },
        ),
        _case(
            "large_adjustment_has_no_balance_equation",
            dispute_overrides={"adjustments": "499.99"},
        ),
        _case(
            "py03_reports_mismatch_without_amount_difference",
            reconciliation_overrides={
                "comparisons": {
                    "paid_amount": {"status": "MISMATCH"},
                },
            },
            expected_status="REVIEW_REQUIRED",
        ),
        _case(
            "py03_mismatch_already_reported",
            extracted_overrides={"paid_amount": "360.00"},
            reconciliation_overrides={
                "comparisons": {
                    "paid_amount": {"status": "MISMATCH"},
                },
            },
            expected_status="REVIEW_REQUIRED",
            expected_rule_violations={"CROSS_SOURCE_PAID_AMOUNT_MATCH"},
        ),
        _case(
            "py03_aggregate_discrepancy_conflicts_with_matching_fields",
            reconciliation_overrides={"status": "DISCREPANCIES_FOUND"},
            expected_status="REVIEW_REQUIRED",
            expected_rule_violations={"UPSTREAM_PY-03_STATUS"},
        ),
        _case(
            "py04_financial_error_is_referenced",
            validation_overrides={
                "status": "INVALID",
                "issues": [
                    {
                        "field": "billedAmount",
                        "severity": "ERROR",
                        "message": "Billed amount conflicts with the source document.",
                    }
                ],
            },
            expected_status="FAILED",
            expected_rule_violations={"UPSTREAM_PY-04_STATUS"},
        ),
        _case(
            "py04_missing_payment_value_is_incomplete",
            dispute_overrides={"paidAmount": None},
            validation_overrides={
                "status": "INCOMPLETE",
                "issues": [
                    {
                        "field": "paidAmount",
                        "severity": "ERROR",
                        "message": "Mandatory paid amount is missing.",
                    }
                ],
            },
            expected_status="INCOMPLETE",
            expected_missing_sources={"dispute.paidAmount"},
            expected_rule_violations={
                "CROSS_SOURCE_PAID_AMOUNT_AVAILABLE",
                "UPSTREAM_PY-04_STATUS",
            },
        ),
        _case(
            "py04_invalid_status_without_financial_issues",
            validation_overrides={"status": "INVALID"},
            expected_status="FAILED",
            expected_rule_violations={"UPSTREAM_PY-04_STATUS"},
        ),
        _case(
            "py04_incomplete_status_without_financial_issues",
            validation_overrides={"status": "INCOMPLETE"},
            expected_status="INCOMPLETE",
            expected_rule_violations={"UPSTREAM_PY-04_STATUS"},
        ),
    )


def _actual_invalid_sources(result):
    return {
        entry["source_field"]
        for field_sources in result["validated_amounts"].values()
        for entry in field_sources.values()
        if isinstance(entry, dict) and entry["valid"] is False
    }


def _actual_missing_sources(result):
    return {
        entry["source_field"]
        for field_sources in result["validated_amounts"].values()
        for entry in field_sources.values()
        if isinstance(entry, dict) and entry["availability"] == "UNAVAILABLE"
    }


def _actual_rule_violations(result):
    violations = set()
    if _actual_invalid_sources(result):
        violations.add("PAYMENT_AMOUNT_FINITE_NONNEGATIVE")
    for field_name, rule_id in _CROSS_SOURCE_RULES.items():
        if result["comparisons"][field_name]["status"] in (
            "MISMATCH",
            "MISMATCH_REPORTED_UPSTREAM",
        ):
            violations.add(rule_id)
    for comparison_name, rule_id in _BOUND_RULES.items():
        if result["comparisons"][comparison_name]["status"] in (
            "FAILED",
            "FAILED_REPORTED_UPSTREAM",
        ):
            violations.add(rule_id)
    for item in result["rules_evaluated"]:
        if item["result"] == "FAILED" and item["rule_id"] in {
            "PAYMENT_ADJUSTMENT_NONNEGATIVE",
            "PAYMENT_MEMBER_RESPONSIBILITY_NONNEGATIVE",
        }:
            violations.add(item["rule_id"])
    violations.update(
        issue["rule_id"]
        for issue in (*result["issues"], *result["warnings"])
        if issue["rule_id"].endswith("_AVAILABLE")
        or issue["rule_id"] == "PAYMENT_DISPUTED_AMOUNT_BILLED_UNAVAILABLE"
    )
    return violations


def _binary_metrics(expected, actual):
    true_positive = sum(
        expected_value and actual_value
        for expected_value, actual_value in zip(expected, actual, strict=True)
    )
    false_positive = sum(
        not expected_value and actual_value
        for expected_value, actual_value in zip(expected, actual, strict=True)
    )
    false_negative = sum(
        expected_value and not actual_value
        for expected_value, actual_value in zip(expected, actual, strict=True)
    )
    true_negative = sum(
        not expected_value and not actual_value
        for expected_value, actual_value in zip(expected, actual, strict=True)
    )
    precision = (
        true_positive / (true_positive + false_positive)
        if true_positive + false_positive
        else None
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if true_positive + false_negative
        else None
    )
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall
        else 0.0
    )
    return (
        true_positive,
        false_positive,
        false_negative,
        true_negative,
        precision,
        recall,
        f1,
    )


class PaymentValidationBenchmarkTests(unittest.TestCase):
    def test_synthetic_payment_validation_benchmark(self):
        cases = _benchmark_cases()
        confusion = {
            expected: {actual: 0 for actual in _OUTCOMES}
            for expected in _OUTCOMES
        }
        expected_invalid_sources = []
        actual_invalid_sources = []
        expected_missing_sources = []
        actual_missing_sources = []
        expected_rule_violations = []
        actual_rule_violations = []
        expected_detections = []
        actual_detections = []
        outcome_correct = 0
        calculation_checks = 0
        calculation_matches = 0
        started = perf_counter()

        for case in cases:
            result = validate_payment(
                case["dispute"],
                case["document_result"],
                case["reconciliation_result"],
                case["validation_result"],
            )
            confusion[case["expected_status"]][result["status"]] += 1
            outcome_correct += case["expected_status"] == result["status"]

            expected_invalid = case["expected_invalid_sources"]
            actual_invalid = _actual_invalid_sources(result)
            expected_missing = case["expected_missing_sources"]
            actual_missing = _actual_missing_sources(result)
            expected_invalid_sources.append(expected_invalid)
            actual_invalid_sources.append(actual_invalid)
            expected_missing_sources.append(expected_missing)
            actual_missing_sources.append(actual_missing)
            expected_rule_violations.append(case["expected_rule_violations"])
            actual_rule_violations.append(_actual_rule_violations(result))

            if case["expected_status"] != "INCOMPLETE":
                expected_detections.append(
                    case["expected_status"] in {"FAILED", "REVIEW_REQUIRED"}
                )
                actual_detections.append(
                    result["status"] in {"FAILED", "REVIEW_REQUIRED"}
                )

            for comparison_name, expected in case["expected_calculations"].items():
                actual = result["comparisons"][comparison_name]
                for key in ("status", "difference"):
                    if key in expected:
                        calculation_checks += 1
                        calculation_matches += expected[key] == actual[key]
                        self.assertEqual(actual[key], expected[key], case["case_id"])
                if "amount_minus_billed" in expected:
                    actual_differences = [
                        evaluation["amount_minus_billed"]
                        for evaluation in actual["evaluations"]
                    ]
                    calculation_checks += len(expected["amount_minus_billed"])
                    calculation_matches += sum(
                        expected_value == actual_value
                        for expected_value, actual_value in zip(
                            expected["amount_minus_billed"],
                            actual_differences,
                            strict=True,
                        )
                    )
                    self.assertEqual(
                        actual_differences,
                        expected["amount_minus_billed"],
                        case["case_id"],
                    )

            print(
                case["case_id"],
                "expected/actual=",
                (case["expected_status"], result["status"]),
                "invalid_sources=",
                (sorted(expected_invalid), sorted(actual_invalid)),
                "missing_sources=",
                (sorted(expected_missing), sorted(actual_missing)),
                "comparisons=",
                {
                    name: (item["status"], item["difference"])
                    for name, item in result["comparisons"].items()
                    if item.get("difference") is not None
                },
                "rule_findings=",
                (
                    sorted(case["expected_rule_violations"]),
                    sorted(_actual_rule_violations(result)),
                ),
                "review_required=",
                result["review_required"],
            )

        elapsed_ms = (perf_counter() - started) * 1000
        count = len(cases)
        print("outcome_confusion_matrix expected_rows/actual_columns=", confusion)
        print(
            "outcome_accuracy=",
            round(outcome_correct / count, 4),
            f"({outcome_correct}/{count})",
        )
        discrepancy_metrics = _binary_metrics(expected_detections, actual_detections)
        print(
            "discrepancy_detection TP/FP/FN/TN=",
            discrepancy_metrics[:4],
            "precision/recall/F1=",
            tuple(
                None if value is None else round(value, 4)
                for value in discrepancy_metrics[4:]
            ),
            f"(n={len(expected_detections)} determinate cases; INCOMPLETE excluded)",
        )

        invalid_sources = sorted(
            set().union(*expected_invalid_sources, *actual_invalid_sources)
        )
        for source_field in invalid_sources:
            metrics = _binary_metrics(
                [source_field in expected for expected in expected_invalid_sources],
                [source_field in actual for actual in actual_invalid_sources],
            )
            print(
                "invalid_amount",
                source_field,
                "TP/FP/FN/TN=",
                metrics[:4],
                "precision/recall/F1=",
                tuple(
                    None if value is None else round(value, 4)
                    for value in metrics[4:]
                ),
            )
        all_sources = _SOURCE_FIELDS
        expected_missing_labels = [
            source_field in expected
            for expected in expected_missing_sources
            for source_field in all_sources
        ]
        actual_missing_labels = [
            source_field in actual
            for actual in actual_missing_sources
            for source_field in all_sources
        ]
        missing_metrics = _binary_metrics(
            expected_missing_labels,
            actual_missing_labels,
        )
        print(
            "missing_amount_detection TP/FP/FN/TN=",
            missing_metrics[:4],
            "precision/recall/F1=",
            tuple(
                None if value is None else round(value, 4)
                for value in missing_metrics[4:]
            ),
            f"(n={len(expected_missing_labels)} source checks)",
        )

        rule_ids = sorted(
            set().union(*expected_rule_violations, *actual_rule_violations)
        )
        for rule_id in rule_ids:
            metrics = _binary_metrics(
                [rule_id in expected for expected in expected_rule_violations],
                [rule_id in actual for actual in actual_rule_violations],
            )
            print(
                "rule",
                rule_id,
                "TP/FP/FN/TN=",
                metrics[:4],
                "precision/recall/F1=",
                tuple(
                    None if value is None else round(value, 4)
                    for value in metrics[4:]
                ),
            )
        print(
            "monetary_calculations=",
            f"{calculation_matches}/{calculation_checks} matched expected Decimal results",
        )
        print(
            "processing_time_ms_per_case=",
            round(elapsed_ms / count, 4),
            f"(n={count}, in-memory service only)",
        )
        self.assertEqual(len(cases), 37)
        self.assertEqual(calculation_matches, calculation_checks)

    def test_standalone_agent_graph_and_decimal_safe_serialization(self):
        case = _benchmark_cases()[0]
        inputs = {
            "dispute": {
                **case["dispute"],
                "billedAmount": Decimal("500.00"),
            },
            "document_result": {
                **case["document_result"],
                "extracted_fields": {
                    **case["document_result"]["extracted_fields"],
                    "billed_amount": Decimal("500.00"),
                },
            },
            "reconciliation_result": case["reconciliation_result"],
            "validation_result": case["validation_result"],
        }
        result = PaymentValidationAgent().validate(**inputs)
        self.assertEqual(result["agent_id"], "PY-06")
        self.assertEqual(result["status"], "PASSED")
        self.assertFalse(result["review_required"])
        self.assertEqual(
            result["validated_amounts"]["billed_amount"]["dispute"]["decimal_value"],
            "500.00",
        )
        json.dumps(result, allow_nan=False)

        graph_result = payment_validation_graph.invoke(inputs)
        self.assertEqual(graph_result["payment_validation_result"]["status"], "PASSED")
        self.assertNotIn("error", graph_result)

    def test_malformed_and_missing_input_errors_are_safe(self):
        case = _benchmark_cases()[0]
        agent = PaymentValidationAgent()
        with self.assertRaisesRegex(ValueError, "valid dispute mapping"):
            agent.validate(
                None,
                case["document_result"],
                case["reconciliation_result"],
                case["validation_result"],
            )
        with self.assertRaisesRegex(ValueError, "could not be processed"):
            agent.validate(
                case["dispute"],
                {"extracted_fields": []},
                case["reconciliation_result"],
                case["validation_result"],
            )
        graph_result = payment_validation_graph.invoke(
            {
                "dispute": case["dispute"],
                "document_result": {"extracted_fields": []},
                "reconciliation_result": case["reconciliation_result"],
                "validation_result": case["validation_result"],
            }
        )
        self.assertEqual(
            graph_result["error"],
            "Document result must contain an extracted_fields dictionary.",
        )
        self.assertNotIn("payment_validation_result", graph_result)


if __name__ == "__main__":
    unittest.main()
