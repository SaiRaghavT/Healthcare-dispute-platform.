import unittest
from decimal import Decimal
from time import perf_counter

from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)
from backend.app.modules.payer_preidr.services.claim_reconciliation_service import (
    normalize_amount,
    reconcile_claim,
)


_FIELDS = (
    "claim_id",
    "service_date",
    "billed_amount",
    "allowed_amount",
    "paid_amount",
    "diagnosis_codes",
)
_AMOUNT_FIELDS = ("billed_amount", "allowed_amount", "paid_amount")
_OUTCOMES = (
    "RECONCILED",
    "DISCREPANCIES_FOUND",
    "INSUFFICIENT_DATA",
    "INVALID_DATA",
    "DOCUMENT_REVIEW_REQUIRED",
)


def _case(
    case_id,
    *,
    dispute_overrides=None,
    extracted_overrides=None,
    document_overrides=None,
    expected_outcome="RECONCILED",
    expected_fields=None,
    expected_non_comparable=None,
    score_outcome=True,
):
    dispute = {
        "id": "PD-SYN-RECON-001",
        "claimId": "CLM-SYN-001",
        "provider": "Synthetic Provider One",
        "member": "Synthetic Member One",
        "serviceDate": "2026-10-15",
        "billedAmount": Decimal("1500.00"),
        "allowedAmount": Decimal("1200.00"),
        "paidAmount": Decimal("1000.00"),
        "claim": {"diagnosisCodes": ["J18.9", "I10"]},
    }
    extracted_fields = {
        "claim_id": "CLM-SYN-001",
        "service_date": "10/15/2026",
        "billed_amount": "$1,500.00",
        "allowed_amount": "1200.00",
        "paid_amount": Decimal("1000.00"),
        "diagnosis_codes": ["I10", "J18.9"],
        "member_id": "MEM-SYN-001",
        "provider_id": "1234567893",
        "procedure_codes": ["99213"],
    }
    dispute.update(dispute_overrides or {})
    extracted_fields.update(extracted_overrides or {})
    document_result = {
        "status": "FIELDS_EXTRACTED",
        "review_required": False,
        "extracted_fields": extracted_fields,
        "conflicts": [],
    }
    document_result.update(document_overrides or {})
    expected_statuses = {field: "MATCH" for field in _FIELDS}
    expected_statuses.update(expected_fields or {})
    return {
        "case_id": case_id,
        "dispute": dispute,
        "document_result": document_result,
        "expected_outcome": expected_outcome,
        "expected_fields": expected_statuses,
        "expected_non_comparable": set(expected_non_comparable or ()),
        "score_outcome": score_outcome,
    }


def _benchmark_cases():
    return (
        _case("all_fields_match"),
        _case(
            "numeric_amount_formats_are_equal",
            dispute_overrides={
                "billedAmount": Decimal("1500"),
                "allowedAmount": "1200",
                "paidAmount": 1000,
            },
            extracted_overrides={
                "billed_amount": "1,500.00",
                "allowed_amount": Decimal("1200.00"),
                "paid_amount": "1000.00",
            },
        ),
        _case(
            "claim_id_mismatch",
            extracted_overrides={"claim_id": "CLM-SYN-999"},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"claim_id": "MISMATCH"},
        ),
        _case(
            "service_date_mismatch",
            extracted_overrides={"service_date": "2026-10-16"},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"service_date": "MISMATCH"},
        ),
        _case(
            "billed_amount_mismatch",
            extracted_overrides={"billed_amount": "1510.00"},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"billed_amount": "MISMATCH"},
        ),
        _case(
            "allowed_amount_mismatch",
            extracted_overrides={"allowed_amount": "1190.00"},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"allowed_amount": "MISMATCH"},
        ),
        _case(
            "paid_amount_mismatch",
            extracted_overrides={"paid_amount": "990.00"},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"paid_amount": "MISMATCH"},
        ),
        _case(
            "diagnosis_code_mismatch",
            extracted_overrides={"diagnosis_codes": ["J18.9", "E11.9"]},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"diagnosis_codes": "MISMATCH"},
        ),
        _case(
            "provider_identity_cannot_be_compared",
            dispute_overrides={"provider": "Different Synthetic Provider"},
            extracted_overrides={"provider_id": "9876543210"},
            expected_non_comparable={"provider_id"},
            score_outcome=False,
        ),
        _case(
            "member_identity_cannot_be_compared",
            dispute_overrides={"member": "Different Synthetic Member"},
            extracted_overrides={"member_id": "MEM-SYN-999"},
            expected_non_comparable={"member_id"},
            score_outcome=False,
        ),
        _case(
            "missing_claim_id",
            dispute_overrides={"claimId": None},
            expected_outcome="INSUFFICIENT_DATA",
            expected_fields={"claim_id": "NOT_AVAILABLE"},
        ),
        _case(
            "missing_document_paid_amount",
            extracted_overrides={"paid_amount": None},
            expected_outcome="INSUFFICIENT_DATA",
            expected_fields={"paid_amount": "NOT_AVAILABLE"},
        ),
        _case(
            "multiple_discrepancies",
            extracted_overrides={
                "claim_id": "CLM-SYN-998",
                "service_date": "2026-10-16",
                "billed_amount": "1510.00",
                "allowed_amount": "1190.00",
                "paid_amount": "990.00",
                "diagnosis_codes": ["E11.9"],
            },
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={
                "claim_id": "MISMATCH",
                "service_date": "MISMATCH",
                "billed_amount": "MISMATCH",
                "allowed_amount": "MISMATCH",
                "paid_amount": "MISMATCH",
                "diagnosis_codes": "MISMATCH",
            },
        ),
        _case(
            "zero_amounts_match",
            dispute_overrides={
                "billedAmount": Decimal("0.00"),
                "allowedAmount": Decimal("0.00"),
                "paidAmount": Decimal("0.00"),
            },
            extracted_overrides={
                "billed_amount": "0",
                "allowed_amount": "0.00",
                "paid_amount": Decimal("0"),
            },
        ),
        _case(
            "zero_denominator_amount_mismatch",
            dispute_overrides={"billedAmount": Decimal("0.00")},
            extracted_overrides={"billed_amount": "0.50"},
            expected_outcome="DISCREPANCIES_FOUND",
            expected_fields={"billed_amount": "MISMATCH"},
        ),
        _case(
            "negative_monetary_value",
            dispute_overrides={"billedAmount": Decimal("-1.00")},
            expected_outcome="INVALID_DATA",
            expected_fields={"billed_amount": "INVALID_VALUE"},
        ),
        _case(
            "unsupported_decimal_precision",
            extracted_overrides={"billed_amount": "1500.001"},
            expected_outcome="INVALID_DATA",
            expected_fields={"billed_amount": "INVALID_VALUE"},
        ),
        _case(
            "invalid_monetary_text",
            dispute_overrides={"allowedAmount": "not-an-amount"},
            expected_outcome="INVALID_DATA",
            expected_fields={"allowed_amount": "INVALID_VALUE"},
        ),
        _case(
            "invalid_date",
            extracted_overrides={"service_date": "2026-02-30"},
            expected_outcome="INVALID_DATA",
            expected_fields={"service_date": "INVALID_VALUE"},
        ),
        _case(
            "missing_multiple_extraction_fields",
            extracted_overrides={
                "claim_id": None,
                "service_date": None,
                "billed_amount": None,
                "allowed_amount": None,
                "paid_amount": None,
                "diagnosis_codes": [],
            },
            expected_outcome="INSUFFICIENT_DATA",
            expected_fields={
                "claim_id": "NOT_AVAILABLE",
                "service_date": "NOT_AVAILABLE",
                "billed_amount": "NOT_AVAILABLE",
                "allowed_amount": "NOT_AVAILABLE",
                "paid_amount": "NOT_AVAILABLE",
                "diagnosis_codes": "NOT_AVAILABLE",
            },
        ),
        _case(
            "document_conflict_flagged_for_review",
            document_overrides={
                "status": "NEEDS_REVIEW",
                "review_required": True,
                "conflicts": ["Synthetic sources disagree on billed amount."],
            },
            expected_outcome="DOCUMENT_REVIEW_REQUIRED",
        ),
        _case(
            "conflict_list_without_review_flag",
            document_overrides={
                "conflicts": ["Synthetic sources disagree on billed amount."],
            },
            expected_outcome="DOCUMENT_REVIEW_REQUIRED",
        ),
        _case(
            "document_only_procedure_code_does_not_change_reconciliation",
            extracted_overrides={"procedure_codes": ["99214"]},
        ),
    )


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
    return true_positive, false_positive, false_negative, true_negative, precision, recall, f1


class ClaimReconciliationBenchmarkTests(unittest.TestCase):
    def test_independently_labeled_synthetic_reconciliation_benchmark(self):
        cases = _benchmark_cases()
        results_by_case = {}
        confusion = {
            expected: {actual: 0 for actual in _OUTCOMES}
            for expected in _OUTCOMES
        }
        field_expected = {field: [] for field in _FIELDS}
        field_actual = {field: [] for field in _FIELDS}
        exact_field_matches = 0
        field_status_correct = 0
        eligible_field_count = 0
        expected_discrepancies = 0
        actual_discrepancies = 0
        expected_missing = 0
        actual_missing = 0
        exact_outcomes = 0
        scored_outcomes = 0
        excluded_outcomes = 0

        started = perf_counter()
        for case in cases:
            result = reconcile_claim(case["dispute"], case["document_result"])
            results_by_case[case["case_id"]] = (case, result)
            actual_outcome = result["status"]
            if case["score_outcome"]:
                confusion[case["expected_outcome"]][actual_outcome] += 1
                exact_outcomes += actual_outcome == case["expected_outcome"]
                scored_outcomes += 1
            else:
                excluded_outcomes += 1
            self.assertTrue(
                {
                    "status",
                    "review_required",
                    "dispute_id",
                    "claim_id",
                    "comparisons",
                    "non_comparable_fields",
                    "document_only_fields",
                    "summary",
                    "sources",
                }.issubset(result)
            )

            expected_count = sum(
                status == "MISMATCH"
                for status in case["expected_fields"].values()
            )
            actual_count = result["summary"]["mismatched_fields"]
            expected_discrepancies += expected_count
            actual_discrepancies += actual_count
            expected_missing += sum(
                status == "NOT_AVAILABLE"
                for status in case["expected_fields"].values()
            )
            actual_missing += result["summary"]["unavailable_fields"]

            for field in _FIELDS:
                expected_status = case["expected_fields"][field]
                actual_status = result["comparisons"][field]["status"]
                if expected_status in ("MATCH", "MISMATCH"):
                    eligible_field_count += 1
                    exact_field_matches += (
                        expected_status == "MATCH" and actual_status == "MATCH"
                    )
                    field_status_correct += expected_status == actual_status
                    field_expected[field].append(expected_status == "MISMATCH")
                    field_actual[field].append(actual_status == "MISMATCH")

            expected_non_comparable = case["expected_non_comparable"]
            actual_non_comparable = {
                name
                for name, value in result["non_comparable_fields"].items()
                if value["status"] == "NOT_COMPARABLE"
            }
            self.assertTrue(expected_non_comparable.issubset(actual_non_comparable))
            print(
                case["case_id"],
                "expected_outcome=",
                case["expected_outcome"],
                "actual_outcome=",
                actual_outcome,
                "expected_discrepancies=",
                sorted(
                    field
                    for field, status in case["expected_fields"].items()
                    if status == "MISMATCH"
                ),
                "actual_discrepancies=",
                sorted(
                    field
                    for field, comparison in result["comparisons"].items()
                    if comparison["status"] == "MISMATCH"
                ),
                "expected_missing_count=",
                sum(
                    status == "NOT_AVAILABLE"
                    for status in case["expected_fields"].values()
                ),
                "actual_missing_count=",
                result["summary"]["unavailable_fields"],
            )
        elapsed_ms = (perf_counter() - started) * 1000

        outcome_accuracy = exact_outcomes / scored_outcomes
        print("outcome_confusion_matrix expected_rows/actual_columns=", confusion)
        print(
            "outcome_accuracy=",
            round(outcome_accuracy, 4),
            f"({exact_outcomes}/{scored_outcomes}, excluded_non_comparable={excluded_outcomes})",
        )
        print(
            "exact_field_match_rate=",
            f"{exact_field_matches}/{eligible_field_count}",
            round(exact_field_matches / eligible_field_count, 4),
        )
        print(
            "field_status_accuracy=",
            f"{field_status_correct}/{eligible_field_count}",
            round(field_status_correct / eligible_field_count, 4),
        )
        print(
            "discrepancies_per_case expected/actual=",
            (expected_discrepancies, actual_discrepancies),
        )
        print("missing_comparison_count expected/actual=", (expected_missing, actual_missing))
        for field in _FIELDS:
            metrics = _binary_metrics(field_expected[field], field_actual[field])
            print(
                field,
                "support=",
                len(field_expected[field]),
                "TP/FP/FN/TN=",
                metrics[:4],
                "precision/recall/F1=",
                tuple(None if value is None else round(value, 4) for value in metrics[4:]),
            )
        all_expected_discrepancies = [
            label for field in _FIELDS for label in field_expected[field]
        ]
        all_actual_discrepancies = [
            label for field in _FIELDS for label in field_actual[field]
        ]
        discrepancy_metrics = _binary_metrics(
            all_expected_discrepancies,
            all_actual_discrepancies,
        )
        print(
            "overall_field_discrepancy_detection TP/FP/FN/TN=",
            discrepancy_metrics[:4],
            "precision/recall/F1=",
            tuple(
                None if value is None else round(value, 4)
                for value in discrepancy_metrics[4:]
            ),
            f"(n={len(all_expected_discrepancies)}, valid comparable field pairs)",
        )

        self.assertEqual(len(cases), 23)
        self.assertEqual(
            results_by_case["conflict_list_without_review_flag"][1]["status"],
            "DOCUMENT_REVIEW_REQUIRED",
        )

        monetary_differences = []
        for case_id, (case, result) in results_by_case.items():
            for field in _AMOUNT_FIELDS:
                comparison = result["comparisons"][field]
                if comparison["status"] != "MISMATCH":
                    continue
                dispute_amount = normalize_amount(comparison["dispute_value"])
                document_amount = normalize_amount(comparison["document_value"])
                if dispute_amount is None or document_amount is None:
                    continue
                difference = document_amount - dispute_amount
                denominator = abs(dispute_amount)
                percentage_variance = (
                    abs(difference) / denominator * Decimal("100")
                    if denominator
                    else None
                )
                monetary_differences.append(
                    {
                        "case_id": case_id,
                        "field": field,
                        "difference": difference,
                        "absolute_difference": abs(difference),
                        "percentage_variance": percentage_variance,
                    }
                )
        print("benchmark_only_monetary_differences=", monetary_differences)
        print(
            "processing_time_ms_per_case=",
            round(elapsed_ms / len(cases), 4),
            f"(n={len(cases)}, in-memory service only)",
        )

    def test_agent_rejects_malformed_input_and_returns_compatible_shape(self):
        base = _benchmark_cases()[0]
        result = claim_reconciliation_agent.run(
            base["dispute"],
            base["document_result"],
        )
        self.assertEqual(result["status"], "RECONCILED")
        self.assertEqual(result["summary"]["matched_fields"], 6)
        with self.assertRaisesRegex(ValueError, "valid dispute"):
            claim_reconciliation_agent.run(None, base["document_result"])
        with self.assertRaisesRegex(ValueError, "valid document result"):
            claim_reconciliation_agent.run(base["dispute"], None)
        malformed_document = {
            **base["document_result"],
            "extracted_fields": [],
        }
        with self.assertRaises(ValueError):
            claim_reconciliation_agent.run(base["dispute"], malformed_document)


if __name__ == "__main__":
    unittest.main()
