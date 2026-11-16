import unittest
from datetime import datetime, timezone
from time import perf_counter

from backend.app.modules.payer_preidr.agents.dispute_intake_agent import (
    DisputeIntakeAgent,
    IntakeResult,
)


_BASE_PAYLOAD = {
    "claimId": "CLM-SYN-1001",
    "provider": "Synthetic Provider",
    "member": "Synthetic Member",
    "serviceDate": "2026-10-10",
    "receivedDate": "2026-10-12",
    "assignedUser": "Synthetic Owner",
    "deadline": "2026-12-10",
    "amount": "500.00",
    "reason": "Synthetic payment discrepancy",
    "billedAmount": "1500.00",
    "paidAmount": "1000.00",
}

_ERROR_RULES = (
    "TEXT_TYPE",
    "INVALID_AMOUNT",
    "DATE_FORMAT",
    "DATE_RELATION",
)


def _intake_cases():
    return (
        {
            "case_id": "complete_valid_intake",
            "payload": dict(_BASE_PAYLOAD),
            "expected_outcome": "VALID",
            "expected_rules": set(),
            "expected_missing": set(),
        },
        {
            "case_id": "non_text_claim_identifier",
            "payload": {**_BASE_PAYLOAD, "claimId": 1001},
            "expected_outcome": "INVALID",
            "expected_rules": {"TEXT_TYPE"},
            "expected_missing": set(),
        },
        {
            "case_id": "malformed_claim_identifier_string",
            "payload": {**_BASE_PAYLOAD, "claimId": "not a canonical claim id"},
            "expected_outcome": "VALID",
            "expected_rules": set(),
            "expected_missing": set(),
        },
        {
            "case_id": "all_mandatory_fields_missing",
            "payload": {
                **_BASE_PAYLOAD,
                "claimId": "",
                "provider": "",
                "member": None,
                "serviceDate": "",
                "receivedDate": "",
                "assignedUser": "",
                "deadline": "",
                "amount": "",
            },
            "expected_outcome": "INCOMPLETE",
            "expected_rules": set(),
            "expected_missing": {
                "Claim ID",
                "Provider",
                "Member",
                "Service date",
                "Received date",
                "Assigned owner",
                "Due date",
                "Amount in dispute",
            },
        },
        {
            "case_id": "provider_and_amount_missing",
            "payload": {**_BASE_PAYLOAD, "provider": " ", "amount": None},
            "expected_outcome": "INCOMPLETE",
            "expected_rules": set(),
            "expected_missing": {"Provider", "Amount in dispute"},
        },
        {
            "case_id": "nested_provider_value",
            "payload": {**_BASE_PAYLOAD, "provider": {"name": "Synthetic"}},
            "expected_outcome": "INVALID",
            "expected_rules": {"TEXT_TYPE"},
            "expected_missing": set(),
        },
        {
            "case_id": "invalid_service_date_format",
            "payload": {**_BASE_PAYLOAD, "serviceDate": "10/10/2026"},
            "expected_outcome": "INVALID",
            "expected_rules": {"DATE_FORMAT"},
            "expected_missing": set(),
        },
        {
            "case_id": "received_before_service",
            "payload": {**_BASE_PAYLOAD, "receivedDate": "2026-10-09"},
            "expected_outcome": "INVALID",
            "expected_rules": {"DATE_RELATION"},
            "expected_missing": set(),
        },
        {
            "case_id": "deadline_before_received",
            "payload": {**_BASE_PAYLOAD, "deadline": "2026-10-11"},
            "expected_outcome": "VALID",
            "expected_rules": set(),
            "expected_missing": set(),
        },
        {
            "case_id": "amount_exceeds_supported_precision",
            "payload": {**_BASE_PAYLOAD, "amount": "500.001"},
            "expected_outcome": "INVALID",
            "expected_rules": {"INVALID_AMOUNT"},
            "expected_missing": set(),
        },
        {
            "case_id": "non_finite_amount",
            "payload": {**_BASE_PAYLOAD, "paidAmount": "NaN"},
            "expected_outcome": "INVALID",
            "expected_rules": {"INVALID_AMOUNT"},
            "expected_missing": set(),
        },
        {
            "case_id": "negative_amount",
            "payload": {**_BASE_PAYLOAD, "billedAmount": "-1.00"},
            "expected_outcome": "INVALID",
            "expected_rules": {"INVALID_AMOUNT"},
            "expected_missing": set(),
        },
        {
            "case_id": "valid_grouped_currency",
            "payload": {**_BASE_PAYLOAD, "amount": "$1,250.00"},
            "expected_outcome": "VALID",
            "expected_rules": set(),
            "expected_missing": set(),
        },
        {
            "case_id": "financial_values_not_consistent",
            "payload": {
                **_BASE_PAYLOAD,
                "amount": "500.00",
                "billedAmount": "1500.00",
                "paidAmount": "1200.00",
            },
            "expected_outcome": "VALID",
            "expected_rules": set(),
            "expected_missing": set(),
        },
    )


def _error_rules(errors):
    rules = set()
    for error in errors:
        if "must be text" in error:
            rules.add("TEXT_TYPE")
        if "must be a valid amount" in error or "finite, non-negative" in error:
            rules.add("INVALID_AMOUNT")
        if "must use YYYY-MM-DD format" in error:
            rules.add("DATE_FORMAT")
        if "cannot be before the service date" in error:
            rules.add("DATE_RELATION")
    return rules


def _outcome(result):
    if result.validation_errors:
        return "INVALID"
    if result.missing_fields:
        return "INCOMPLETE"
    return "VALID"


def _counts(expected, actual):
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


def _duplicate_cases(repeated_dispute):
    base = dict(_BASE_PAYLOAD)
    matching = {
        "id": "PD-SYN-EXISTING",
        "claimId": base["claimId"],
        "provider": base["provider"],
        "member": base["member"],
        "serviceDate": base["serviceDate"],
    }
    return (
        {
            "case_id": "exact_four_field_match",
            "candidate": base,
            "existing": [matching],
            "expected": "DUPLICATE",
        },
        {
            "case_id": "case_and_whitespace_normalized_match",
            "candidate": {
                **base,
                "claimId": " clm-syn-1001 ",
                "provider": " synthetic provider ",
                "member": "SYNTHETIC MEMBER",
            },
            "existing": [matching],
            "expected": "DUPLICATE",
        },
        {
            "case_id": "same_identity_different_dispute_details",
            "candidate": {**base, "amount": "900.00", "reason": "Different synthetic reason"},
            "existing": [matching],
            "expected": "DUPLICATE",
        },
        {
            "case_id": "similar_but_distinct_claim_identifier",
            "candidate": {**base, "claimId": "CLM-SYN-1002"},
            "existing": [matching],
            "expected": "DISTINCT",
        },
        {
            "case_id": "different_provider",
            "candidate": {**base, "provider": "Another Synthetic Provider"},
            "existing": [matching],
            "expected": "DISTINCT",
        },
        {
            "case_id": "different_member",
            "candidate": {**base, "member": "Another Synthetic Member"},
            "existing": [matching],
            "expected": "DISTINCT",
        },
        {
            "case_id": "different_service_date",
            "candidate": {**base, "serviceDate": "2026-10-11"},
            "existing": [matching],
            "expected": "DISTINCT",
        },
        {
            "case_id": "no_existing_disputes",
            "candidate": base,
            "existing": [],
            "expected": "DISTINCT",
        },
        {
            "case_id": "repeated_submission_after_first_registration",
            "candidate": base,
            "existing": [repeated_dispute],
            "expected": "DUPLICATE",
        },
        {
            "case_id": "partial_candidate_identity",
            "candidate": {**base, "provider": ""},
            "existing": [matching],
            "expected": "INDETERMINATE",
        },
        {
            "case_id": "partial_existing_identity",
            "candidate": base,
            "existing": [{**matching, "member": ""}],
            "expected": "INDETERMINATE",
        },
    )


class DisputeIntakeBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.agent = DisputeIntakeAgent(
            id_generator=lambda: "SYNTH001",
            clock=lambda: datetime(2026, 11, 5, tzinfo=timezone.utc),
        )

    def test_independently_labeled_intake_benchmark(self):
        cases = _intake_cases()
        matrix = {
            expected: {actual: 0 for actual in ("VALID", "INCOMPLETE", "INVALID")}
            for expected in ("VALID", "INCOMPLETE", "INVALID")
        }
        expected_rules = {rule: [] for rule in _ERROR_RULES}
        actual_rules = {rule: [] for rule in _ERROR_RULES}
        missing_true_positive = 0
        missing_false_positive = 0
        missing_false_negative = 0
        exact_missing_cases = 0

        started = perf_counter()
        results = []
        for case in cases:
            result = self.agent.register(case["payload"], [])
            results.append(result)
            self.assertIsInstance(result, IntakeResult)
            if result.dispute is not None:
                self.assertTrue(
                    {
                        "id",
                        "claimId",
                        "provider",
                        "member",
                        "serviceDate",
                        "amount",
                        "currentStage",
                        "status",
                        "claim",
                        "auditHistory",
                    }.issubset(result.dispute)
                )
            predicted_outcome = _outcome(result)
            matrix[case["expected_outcome"]][predicted_outcome] += 1
            predicted_rules = _error_rules(result.validation_errors)
            for rule in _ERROR_RULES:
                expected_rules[rule].append(rule in case["expected_rules"])
                actual_rules[rule].append(rule in predicted_rules)

            expected_missing = case["expected_missing"]
            predicted_missing = set(result.missing_fields)
            missing_true_positive += len(expected_missing & predicted_missing)
            missing_false_positive += len(predicted_missing - expected_missing)
            missing_false_negative += len(expected_missing - predicted_missing)
            exact_missing_cases += expected_missing == predicted_missing
            print(
                case["case_id"],
                "expected=",
                case["expected_outcome"],
                "actual=",
                predicted_outcome,
                "expected_missing=",
                sorted(expected_missing),
                "actual_missing=",
                sorted(predicted_missing),
            )
        elapsed_ms = (perf_counter() - started) * 1000

        total = len(cases)
        correct = sum(matrix[label][label] for label in matrix)
        print("intake_outcome_matrix expected_rows/actual_columns=", matrix)
        print("intake_outcome_accuracy=", round(correct / total, 4), f"({correct}/{total})")
        for rule in _ERROR_RULES:
            metrics = _counts(expected_rules[rule], actual_rules[rule])
            print(
                rule,
                "TP/FP/FN/TN=",
                metrics[:4],
                "precision/recall/F1=",
                tuple(None if value is None else round(value, 4) for value in metrics[4:]),
            )

        missing_precision = (
            missing_true_positive / (missing_true_positive + missing_false_positive)
            if missing_true_positive + missing_false_positive
            else None
        )
        missing_recall = (
            missing_true_positive / (missing_true_positive + missing_false_negative)
            if missing_true_positive + missing_false_negative
            else None
        )
        print(
            "missing_field_detection TP/FP/FN=",
            (missing_true_positive, missing_false_positive, missing_false_negative),
            "precision/recall=",
            (missing_precision, missing_recall),
            "exact_case_accuracy=",
            f"{exact_missing_cases}/{total}",
        )
        print(
            "processing_time_ms_per_case=",
            round(elapsed_ms / total, 4),
            f"(n={total}, no database)",
        )

    def test_synthetic_duplicate_detection_benchmark(self):
        first = self.agent.register(_BASE_PAYLOAD, [])
        self.assertIsNotNone(first.dispute)
        cases = _duplicate_cases(first.dispute)
        expected = []
        predicted = []
        indeterminate = 0

        for case in cases:
            result = self.agent.register(case["candidate"], case["existing"])
            actual_status = result.duplicate_check_status
            print(
                case["case_id"],
                "expected=",
                case["expected"],
                "actual=",
                actual_status,
            )
            if case["expected"] == "INDETERMINATE":
                indeterminate += 1
                self.assertEqual(actual_status, "INDETERMINATE")
                continue
            expected.append(case["expected"] == "DUPLICATE")
            predicted.append(actual_status == "DUPLICATE")

        metrics = _counts(expected, predicted)
        true_positive, false_positive, false_negative, true_negative = metrics[:4]
        accuracy = (true_positive + true_negative) / len(expected)
        print(
            "duplicate_confusion_matrix TP/FP/FN/TN=",
            metrics[:4],
            "precision/recall/F1=",
            tuple(None if value is None else round(value, 4) for value in metrics[4:]),
            "accuracy=",
            round(accuracy, 4),
            f"(n={len(expected)}, indeterminate_excluded={indeterminate})",
        )

    def test_malformed_call_shape_is_rejected(self):
        with self.assertRaisesRegex(TypeError, "payload must be a mapping"):
            self.agent.register(None, [])

    def test_partial_duplicate_identity_is_registered_as_incomplete(self):
        existing = {
            "id": "PD-SYN-EXISTING",
            "claimId": _BASE_PAYLOAD["claimId"],
            "provider": _BASE_PAYLOAD["provider"],
            "member": _BASE_PAYLOAD["member"],
            "serviceDate": _BASE_PAYLOAD["serviceDate"],
        }

        result = self.agent.register(
            {**_BASE_PAYLOAD, "provider": ""},
            [existing],
        )

        self.assertEqual(result.duplicates, ())
        self.assertIn("Provider", result.missing_fields)
        self.assertIsNotNone(result.dispute)
        self.assertEqual(result.dispute["currentStage"], "Dispute Intake")
        self.assertEqual(result.duplicate_check_status, "INDETERMINATE")
        self.assertTrue(result.duplicate_check_review_required)


if __name__ == "__main__":
    unittest.main()
