import unittest
from collections import Counter
from datetime import date
from time import perf_counter

from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)
from backend.app.modules.payer_preidr.services.data_validation_service import (
    CATEGORY_COMPLETENESS,
    CATEGORY_CONFLICT,
    CATEGORY_CONSISTENCY,
    CATEGORY_FORMAT,
    ValidationPackageResult,
    validate_dispute_package,
)


_CLOCK = date(2026, 11, 1)
_MANDATORY_FIELDS = (
    "claimId",
    "provider",
    "member",
    "serviceDate",
    "receivedDate",
    "deadline",
    "amount",
    "billedAmount",
)
_OUTCOMES = (
    "VALID",
    "INCOMPLETE",
    "INVALID",
    "CONFLICTS_DETECTED",
    "REVIEW_REQUIRED",
)
_DEFAULT_DOCUMENT = object()


def _case(
    case_id,
    *,
    expected_status="VALID",
    dispute_overrides=None,
    claim_overrides=None,
    extracted_overrides=None,
    document_result=_DEFAULT_DOCUMENT,
    document_overrides=None,
    reconciliation_overrides=None,
    expected_missing=(),
    expected_invalid_fields=(),
    expected_rules=None,
    expected_invalid_data=False,
):
    dispute = {
        "id": "PD-SYN-VAL-001",
        "claimId": "CLM-SYN-001",
        "provider": "Synthetic Provider",
        "member": "Synthetic Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-10-16",
        "deadline": "2026-12-01",
        "amount": "200.00",
        "billedAmount": "500.00",
        "allowedAmount": "300.00",
        "paidAmount": "250.00",
        "adjustments": "10.00",
        "memberResponsibility": "20.00",
        "claim": {
            "diagnosisCodes": ["J18.9", "I10"],
            "procedureCodes": ["99213"],
        },
    }
    dispute.update(dispute_overrides or {})
    if claim_overrides is not None:
        dispute["claim"] = {**dispute.get("claim", {}), **claim_overrides}

    extracted_fields = {
        "claim_id": "CLM-SYN-001",
        "service_date": "2026-10-15",
        "billed_amount": "500.00",
        "allowed_amount": "300.00",
        "paid_amount": "250.00",
        "diagnosis_codes": ["J18.9", "I10"],
        "procedure_codes": ["99213"],
        "provider_id": "1234567893",
        "member_id": "MEM-SYN-001",
    }
    extracted_fields.update(extracted_overrides or {})
    if document_result is _DEFAULT_DOCUMENT:
        document_result = {
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": extracted_fields,
            "conflicts": [],
        }
    if document_overrides:
        document_result = {
            **(document_result or {}),
            **document_overrides,
        }
    reconciliation_result = {
        "status": "RECONCILED",
        "review_required": False,
        "summary": {"matched_fields": 6, "mismatched_fields": 0},
    }
    reconciliation_result.update(reconciliation_overrides or {})
    return {
        "case_id": case_id,
        "dispute": dispute,
        "document_result": document_result,
        "reconciliation_result": reconciliation_result,
        "expected_status": expected_status,
        "expected_missing": set(expected_missing),
        "expected_invalid_fields": set(expected_invalid_fields),
        "expected_rules": dict(expected_rules or {}),
        "expected_invalid_data": expected_invalid_data,
    }


def _benchmark_cases():
    return (
        _case("complete_valid"),
        _case(
            "zero_financial_values",
            dispute_overrides={
                "amount": "0.00",
                "billedAmount": "0.00",
                "allowedAmount": "0.00",
                "paidAmount": "0.00",
                "adjustments": "0.00",
                "memberResponsibility": "0.00",
            },
            extracted_overrides={
                "billed_amount": "0",
                "allowed_amount": "0.00",
                "paid_amount": "0.00",
            },
        ),
        _case(
            "accepted_us_date_formats",
            dispute_overrides={
                "serviceDate": "10/15/2026",
                "receivedDate": "10/16/2026",
                "deadline": "12/01/2026",
            },
        ),
        _case(
            "missing_null_and_empty_mandatory_values",
            expected_status="INCOMPLETE",
            dispute_overrides={
                "claimId": None,
                "provider": "",
                "member": " ",
                "amount": None,
                "billedAmount": "",
            },
            expected_missing={"claimId", "provider", "member", "amount", "billedAmount"},
            expected_rules={
                "completeness.dispute.claimId": "FAILED",
                "completeness.dispute.provider": "FAILED",
                "completeness.dispute.member": "FAILED",
                "completeness.dispute.amount": "FAILED",
                "completeness.dispute.billedAmount": "FAILED",
            },
        ),
        _case(
            "non_text_claim_identifier",
            expected_status="INVALID",
            dispute_overrides={"claimId": 123},
            extracted_overrides={"claim_id": "123"},
            expected_invalid_fields={"claimId"},
            expected_rules={"format.text.claimId": "FAILED"},
            expected_invalid_data=True,
        ),
        _case(
            "non_text_provider_and_member",
            expected_status="INVALID",
            dispute_overrides={"provider": {"name": "Synthetic"}, "member": 42},
            expected_invalid_fields={"provider", "member"},
            expected_rules={
                "format.text.provider": "FAILED",
                "format.text.member": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "invalid_service_date_format",
            expected_status="INVALID",
            dispute_overrides={"serviceDate": "2026-02-30"},
            expected_invalid_fields={"serviceDate"},
            expected_rules={"format.date.serviceDate": "FAILED"},
            expected_invalid_data=True,
        ),
        _case(
            "received_before_service",
            expected_status="INVALID",
            dispute_overrides={
                "serviceDate": "2026-10-20",
                "receivedDate": "2026-10-19",
            },
            extracted_overrides={"service_date": "2026-10-20"},
            expected_rules={
                "consistency.received_on_or_after_service": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "deadline_before_received",
            expected_status="REVIEW_REQUIRED",
            dispute_overrides={"deadline": "2026-10-15"},
            expected_rules={
                "consistency.deadline_on_or_after_received": "WARNING",
            },
        ),
        _case(
            "future_service_date",
            expected_status="REVIEW_REQUIRED",
            dispute_overrides={
                "serviceDate": "2026-12-01",
                "receivedDate": "2026-12-02",
                "deadline": "2027-01-01",
            },
            extracted_overrides={"service_date": "2026-12-01"},
            expected_rules={"consistency.service_date_not_future": "WARNING"},
        ),
        _case(
            "negative_dispute_amount",
            expected_status="INVALID",
            dispute_overrides={"billedAmount": "-1.00"},
            expected_invalid_fields={"billedAmount"},
            expected_rules={"format.amount.billedAmount": "FAILED"},
            expected_invalid_data=True,
        ),
        _case(
            "invalid_amount_text",
            expected_status="INVALID",
            dispute_overrides={"amount": "not-money"},
            expected_invalid_fields={"amount"},
            expected_rules={"format.amount.amount": "FAILED"},
            expected_invalid_data=True,
        ),
        _case(
            "excessive_decimal_precision",
            expected_status="INVALID",
            dispute_overrides={"paidAmount": "250.001"},
            expected_invalid_fields={"paidAmount"},
            expected_rules={"format.amount.paidAmount": "FAILED"},
            expected_invalid_data=True,
        ),
        _case(
            "disputed_amount_exceeds_billed",
            expected_status="CONFLICTS_DETECTED",
            dispute_overrides={"amount": "600.00"},
            expected_rules={
                "conflict.dispute_amount_not_above_billed": "FAILED",
            },
        ),
        _case(
            "allowed_and_paid_exceed_billed",
            expected_status="CONFLICTS_DETECTED",
            dispute_overrides={"allowedAmount": "600.00", "paidAmount": "550.00"},
            extracted_overrides={
                "allowed_amount": "600.00",
                "paid_amount": "550.00",
            },
            expected_rules={
                "conflict.allowed_amount_not_above_billed": "FAILED",
                "conflict.paid_amount_not_above_billed": "FAILED",
            },
        ),
        _case(
            "billed_amount_conflicts_with_document",
            expected_status="CONFLICTS_DETECTED",
            extracted_overrides={"billed_amount": "501.00"},
            expected_rules={
                "conflict.billed_amount_matches_document": "FAILED",
            },
        ),
        _case(
            "allowed_and_paid_document_differences_are_warnings",
            expected_status="REVIEW_REQUIRED",
            extracted_overrides={
                "allowed_amount": "301.00",
                "paid_amount": "249.00",
            },
            expected_rules={
                "conflict.allowed_amount_matches_document": "WARNING",
                "conflict.paid_amount_matches_document": "WARNING",
            },
        ),
        _case(
            "billed_amount_one_cent_tolerance",
            extracted_overrides={"billed_amount": "500.01"},
        ),
        _case(
            "invalid_diagnosis_code",
            expected_status="INVALID",
            claim_overrides={"diagnosisCodes": ["INVALID"]},
            expected_invalid_fields={"claim.diagnosisCodes"},
            expected_rules={"format.diagnosis_code.0": "FAILED"},
            expected_invalid_data=True,
        ),
        _case(
            "valid_u07_1_diagnosis_code",
            claim_overrides={"diagnosisCodes": ["U07.1"]},
            extracted_overrides={"diagnosis_codes": ["U07.1", "I10"]},
        ),
        _case(
            "invalid_procedure_code_is_warning",
            expected_status="REVIEW_REQUIRED",
            claim_overrides={"procedureCodes": ["NOT-A-CODE"]},
            expected_rules={"format.procedure_code.0": "WARNING"},
        ),
        _case(
            "duplicate_diagnosis_and_procedure_values",
            claim_overrides={
                "diagnosisCodes": ["J18.9", "J18.9"],
                "procedureCodes": ["99213", "99213"],
            },
            extracted_overrides={
                "diagnosis_codes": ["J18.9", "I10"],
                "procedure_codes": ["99213"],
            },
        ),
        _case(
            "invalid_document_npi_is_warning",
            expected_status="REVIEW_REQUIRED",
            extracted_overrides={"provider_id": "12345"},
            expected_rules={"format.document.provider_npi": "WARNING"},
        ),
        _case(
            "missing_document_output",
            expected_status="REVIEW_REQUIRED",
            document_result=None,
            expected_rules={"completeness.document.present": "WARNING"},
        ),
        _case(
            "malformed_document_extracted_fields",
            expected_status="REVIEW_REQUIRED",
            document_overrides={"extracted_fields": None},
            expected_rules={"completeness.document.extracted_fields": "WARNING"},
        ),
        _case(
            "negative_document_billed_amount",
            expected_status="INVALID",
            extracted_overrides={"billed_amount": "-1.00"},
            expected_invalid_fields={"document.billed_amount"},
            expected_rules={
                "format.document.amount.billed_amount": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "over_precision_document_billed_amount",
            expected_status="INVALID",
            extracted_overrides={"billed_amount": "500.001"},
            expected_invalid_fields={"document.billed_amount"},
            expected_rules={
                "format.document.amount.billed_amount": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "invalid_document_service_date",
            expected_status="INVALID",
            extracted_overrides={"service_date": "2026-02-30"},
            expected_invalid_fields={"document.service_date"},
            expected_rules={
                "format.document.date.service_date": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "claim_id_conflicts_with_document",
            expected_status="INVALID",
            extracted_overrides={"claim_id": "CLM-SYN-999"},
            expected_rules={
                "consistency.claim_id_matches_document": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "service_date_conflicts_with_document",
            expected_status="INVALID",
            extracted_overrides={"service_date": "2026-10-17"},
            expected_rules={
                "consistency.service_date_matches_document": "FAILED",
            },
            expected_invalid_data=True,
        ),
        _case(
            "unknown_reconciliation_status",
            expected_status="REVIEW_REQUIRED",
            reconciliation_overrides={"status": "UNRECOGNIZED_STATUS"},
            expected_rules={"conflict.reconciliation_acceptable": "WARNING"},
            expected_invalid_data=False,
        ),
        _case(
            "reconciliation_discrepancy",
            expected_status="CONFLICTS_DETECTED",
            reconciliation_overrides={"status": "DISCREPANCIES_FOUND"},
            expected_rules={"conflict.reconciliation_acceptable": "FAILED"},
        ),
        _case(
            "reconciliation_insufficient_data",
            expected_status="REVIEW_REQUIRED",
            reconciliation_overrides={"status": "INSUFFICIENT_DATA"},
            expected_rules={"conflict.reconciliation_acceptable": "WARNING"},
        ),
        _case(
            "document_review_required",
            expected_status="REVIEW_REQUIRED",
            document_overrides={
                "status": "NEEDS_REVIEW",
                "review_required": True,
            },
            expected_rules={"conflict.document_review_not_required": "WARNING"},
        ),
        _case(
            "multiple_validation_failures",
            expected_status="INCOMPLETE",
            dispute_overrides={
                "claimId": "",
                "serviceDate": "not-a-date",
                "billedAmount": "-1.00",
            },
            claim_overrides={"diagnosisCodes": ["INVALID"]},
            expected_missing={"claimId"},
            expected_invalid_fields={
                "serviceDate",
                "billedAmount",
                "claim.diagnosisCodes",
            },
            expected_rules={
                "completeness.dispute.claimId": "FAILED",
                "format.date.serviceDate": "FAILED",
                "format.amount.billedAmount": "FAILED",
                "format.diagnosis_code.0": "FAILED",
            },
            expected_invalid_data=True,
        ),
    )


def _issue_field_sets(result):
    missing = {
        issue.field
        for issue in result.issues
        if issue.category == CATEGORY_COMPLETENESS and issue.severity == "ERROR"
    }
    invalid = {
        issue.field
        for issue in result.issues
        if issue.category == CATEGORY_FORMAT and issue.severity == "ERROR"
    }
    return missing, invalid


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


class DataValidationBenchmarkTests(unittest.TestCase):
    def test_independently_labeled_synthetic_validation_benchmark(self):
        cases = _benchmark_cases()
        confusion = {
            expected: {actual: 0 for actual in _OUTCOMES}
            for expected in _OUTCOMES
        }
        expected_invalid = []
        actual_invalid = []
        expected_missing_by_case = []
        actual_missing_by_case = []
        expected_invalid_by_case = []
        actual_invalid_by_case = []
        expected_violations_by_case = []
        actual_violations_by_case = []
        results = []
        exact_outcomes = 0
        evaluated_rules = Counter()
        passed_rules = Counter()
        failed_rules = Counter()
        warning_rules = Counter()
        skipped_rules = Counter()
        missing_true_positive = 0
        missing_false_positive = 0
        missing_false_negative = 0
        invalid_field_true_positive = 0
        invalid_field_false_positive = 0
        invalid_field_false_negative = 0
        exact_missing_cases = 0
        exact_invalid_cases = 0

        started = perf_counter()
        for case in cases:
            result = validate_dispute_package(
                case["dispute"],
                case["document_result"],
                case["reconciliation_result"],
                clock=_CLOCK,
            )
            results.append((case, result))
            self.assertIsInstance(result, ValidationPackageResult)

            confusion[case["expected_status"]][result.status] += 1
            exact_outcomes += case["expected_status"] == result.status
            actual_missing, actual_invalid_fields = _issue_field_sets(result)
            expected_missing = case["expected_missing"]
            expected_invalid_fields = case["expected_invalid_fields"]
            expected_missing_by_case.append(expected_missing)
            actual_missing_by_case.append(actual_missing)
            expected_invalid_by_case.append(expected_invalid_fields)
            actual_invalid_by_case.append(actual_invalid_fields)
            missing_true_positive += len(expected_missing & actual_missing)
            missing_false_positive += len(actual_missing - expected_missing)
            missing_false_negative += len(expected_missing - actual_missing)
            invalid_field_true_positive += len(
                expected_invalid_fields & actual_invalid_fields
            )
            invalid_field_false_positive += len(
                actual_invalid_fields - expected_invalid_fields
            )
            invalid_field_false_negative += len(
                expected_invalid_fields - actual_invalid_fields
            )
            exact_missing_cases += expected_missing == actual_missing
            exact_invalid_cases += expected_invalid_fields == actual_invalid_fields

            actual_invalid_data = any(
                issue.severity == "ERROR"
                and issue.category in {CATEGORY_FORMAT, CATEGORY_CONSISTENCY}
                for issue in result.issues
            )
            expected_invalid.append(case["expected_invalid_data"])
            actual_invalid.append(actual_invalid_data)

            actual_rule_outcomes = {
                detail["rule_id"]: detail["outcome"]
                for detail in result.rule_details
            }
            actual_violations = {
                rule_id: outcome
                for rule_id, outcome in actual_rule_outcomes.items()
                if outcome in {"FAILED", "WARNING"}
            }
            expected_violations_by_case.append(case["expected_rules"])
            actual_violations_by_case.append(actual_violations)

            evaluated_rules.update(
                detail["rule_id"]
                for detail in result.rule_details
                if detail["outcome"] != "SKIPPED"
            )
            passed_rules.update(
                detail["rule_id"]
                for detail in result.rule_details
                if detail["outcome"] == "PASSED"
            )
            failed_rules.update(
                detail["rule_id"]
                for detail in result.rule_details
                if detail["outcome"] == "FAILED"
            )
            warning_rules.update(
                detail["rule_id"]
                for detail in result.rule_details
                if detail["outcome"] == "WARNING"
            )
            skipped_rules.update(
                detail["rule_id"]
                for detail in result.rule_details
                if detail["outcome"] == "SKIPPED"
            )

            actual_inconsistencies = sum(
                issue.category in {CATEGORY_CONSISTENCY, CATEGORY_CONFLICT}
                for issue in result.issues
            )
            actual_missing_count = len(actual_missing)
            actual_invalid_count = len(actual_invalid_fields)
            print(
                case["case_id"],
                "expected/actual=",
                (case["expected_status"], result.status),
                "missing=",
                (len(expected_missing), actual_missing_count),
                "invalid_fields=",
                (len(expected_invalid_fields), actual_invalid_count),
                "inconsistencies=",
                (
                    sum(
                        rule_id.startswith(("consistency.", "conflict."))
                        for rule_id in case["expected_rules"]
                    ),
                    actual_inconsistencies,
                ),
                "expected_rules=",
                case["expected_rules"],
                "actual_violations=",
                actual_violations,
                "is_valid/review=",
                (result.is_valid, result.review_required),
            )
        elapsed_ms = (perf_counter() - started) * 1000

        count = len(cases)
        print(
            "outcome_confusion_matrix expected_rows/actual_columns=",
            confusion,
        )
        print(
            "outcome_accuracy=",
            round(exact_outcomes / count, 4),
            f"({exact_outcomes}/{count})",
        )
        invalid_metrics = _binary_metrics(expected_invalid, actual_invalid)
        print(
            "invalid_data_detection TP/FP/FN/TN=",
            invalid_metrics[:4],
            "precision/recall/F1=",
            tuple(None if value is None else round(value, 4) for value in invalid_metrics[4:]),
        )

        missing_total = count * len(_MANDATORY_FIELDS)
        missing_metrics = _binary_metrics(
            [
                field in expected
                for expected in expected_missing_by_case
                for field in _MANDATORY_FIELDS
            ],
            [
                field in actual
                for actual in actual_missing_by_case
                for field in _MANDATORY_FIELDS
            ],
        )
        print(
            "missing_field_detection TP/FP/FN/TN=",
            missing_metrics[:4],
            "precision/recall/F1=",
            tuple(None if value is None else round(value, 4) for value in missing_metrics[4:]),
            f"(n={missing_total}; required fields per case)",
            "exact_case_sets=",
            f"{exact_missing_cases}/{count}",
        )
        invalid_fields = sorted(
            set().union(*expected_invalid_by_case, *actual_invalid_by_case)
        )
        for field in invalid_fields:
            metrics = _binary_metrics(
                [field in expected for expected in expected_invalid_by_case],
                [field in actual for actual in actual_invalid_by_case],
            )
            print(
                "invalid_field",
                field,
                "TP/FP/FN/TN=",
                metrics[:4],
                "precision/recall/F1=",
                tuple(None if value is None else round(value, 4) for value in metrics[4:]),
            )
        print(
            "invalid_field_exact_case_sets=",
            f"{exact_invalid_cases}/{count}",
            "aggregate_counts=",
            (
                invalid_field_true_positive,
                invalid_field_false_positive,
                invalid_field_false_negative,
            ),
        )

        rule_ids = sorted(
            {
                rule_id
                for rules in expected_violations_by_case
                for rule_id in rules
            }
            | {
                rule_id
                for rules in actual_violations_by_case
                for rule_id in rules
            }
        )
        per_rule_metrics = {}
        for rule_id in rule_ids:
            labels = []
            predictions = []
            for index in range(count):
                expected = expected_violations_by_case[index]
                actual = actual_violations_by_case[index]
                if rule_id not in expected and rule_id not in actual:
                    continue
                labels.append(rule_id in expected)
                predictions.append(rule_id in actual)
            metrics = _binary_metrics(labels, predictions)
            per_rule_metrics[rule_id] = metrics
            print(
                "rule",
                rule_id,
                "TP/FP/FN=",
                metrics[:3],
                "precision/recall/F1=",
                tuple(None if value is None else round(value, 4) for value in metrics[4:]),
            )

        all_rule_ids = sorted(
            set(evaluated_rules)
            | set(passed_rules)
            | set(failed_rules)
            | set(warning_rules)
            | set(skipped_rules)
        )
        print(
            "rule_status_counts_by_id=",
            {
                rule_id: {
                    "PASSED": passed_rules[rule_id],
                    "FAILED": failed_rules[rule_id],
                    "WARNING": warning_rules[rule_id],
                    "SKIPPED": skipped_rules[rule_id],
                }
                for rule_id in all_rule_ids
            },
        )
        print(
            "rule_outcome_inventory evaluated/passed/failed/warning/skipped=",
            (len(evaluated_rules), len(passed_rules), len(failed_rules), len(warning_rules), len(skipped_rules)),
        )
        print(
            "processing_time_ms_per_case=",
            round(elapsed_ms / count, 4),
            f"(n={count}, fixed clock, in-memory service only)",
        )
        self.assertEqual(len(cases), 35)
        self.assertEqual(
            results[0][1].summary["evaluated_rules"],
            results[0][1].summary["passed_rules"]
            + results[0][1].summary["failed_rules"]
            + results[0][1].summary["warning_rules"],
        )

    def test_agent_graph_shape_and_malformed_inputs(self):
        base = _benchmark_cases()[0]
        result = data_validation_agent.validate(
            base["dispute"],
            base["document_result"],
            base["reconciliation_result"],
        )
        self.assertEqual(result["status"], "VALID")
        self.assertTrue(result["is_valid"])
        self.assertFalse(result["review_required"])
        self.assertIn("summary", result)
        self.assertIn("rule_details", result)
        self.assertIn("issues_by_category", result)
        with self.assertRaises(ValueError):
            data_validation_agent.validate(None)
        with self.assertRaises(ValueError):
            data_validation_agent.validate(base["dispute"], document_result="invalid")
        with self.assertRaises(ValueError):
            data_validation_agent.validate(
                base["dispute"],
                reconciliation_result="invalid",
            )


if __name__ == "__main__":
    unittest.main()
