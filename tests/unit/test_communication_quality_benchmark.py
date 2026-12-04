import unittest

from backend.app.modules.payer_preidr.schemas.agent_results import (
    CommunicationQualityResult,
)
from backend.app.modules.payer_preidr.services.communication_quality_service import (
    evaluate_communication_quality,
)


_REQUIRED_INFORMATION = ["claimId", "provider", "serviceDate", "reason"]
_TONE_REVIEW_TERMS = ["guaranteed approval", "immediately threaten"]


def _payload(
    draft,
    *,
    dispute=None,
    reconciliation_status="DISCREPANCIES_FOUND",
    payment_status="REVIEW_REQUIRED",
    evidence_status="REVIEW_REQUIRED",
):
    return {
        "dispute": dispute
        or {
            "id": "PD-SYNTH-A",
            "claimId": "CLM-SYNTH-A",
            "provider": "North Care",
            "serviceDate": "2026-03-10",
            "reason": "Payment differs from EOB.",
            "billedAmount": "500.00",
            "paidAmount": "300.00",
        },
        "reconciliation_result": {"status": reconciliation_status},
        "validation_result": {"status": "REVIEW_REQUIRED"},
        "payment_validation_result": {"status": payment_status},
        "evidence_readiness_result": {"readiness_status": evidence_status},
        "communication_draft": draft,
        "required_information": _REQUIRED_INFORMATION,
        "max_sentence_words": 18,
        "tone_review_terms": _TONE_REVIEW_TERMS,
    }


BENCHMARK_CASES = (
    {
        "case_id": "clear_complete_pass",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "The reason is Payment differs from EOB. We request review of the submitted information.",
            reconciliation_status="RECONCILED",
            payment_status="PASSED",
            evidence_status="READY",
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "required_reason_missing",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "We request further review of the submitted information."
        ),
        "expected_findings": {"MISSING_INFORMATION"},
    },
    {
        "case_id": "unsupported_numeric_claim",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "The additional reimbursement requested is $999.99. "
            "Payment differs from EOB."
        ),
        "expected_findings": {"UNSUPPORTED_NUMERIC"},
    },
    {
        "case_id": "contradicts_upstream_results",
        "payload": _payload(
            "The claim is fully reconciled, payment passed, paid in full, and all evidence is complete. "
            "Claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB.",
            payment_status="FAILED",
            evidence_status="INCOMPLETE",
        ),
        "expected_findings": {"CONTRADICTION"},
    },
    {
        "case_id": "ambiguous_vague_wording",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB. The circumstances are unclear and may be concerning; "
            "please decide what to do."
        ),
        "expected_findings": {"AMBIGUOUS_WORDING"},
    },
    {
        "case_id": "negated_ambiguous_wording",
        "payload": _payload(
            "This draft is not unclear. Please review claim CLM-SYNTH-A for North Care "
            "on 2026-03-10. Reason: Payment differs from EOB."
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "instructs_to_avoid_vague_wording",
        "payload": _payload(
            "Avoid vague wording. Please review claim CLM-SYNTH-A for North Care "
            "on 2026-03-10. Reason: Payment differs from EOB."
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "excessively_long_sentence",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10 because Payment differs from EOB "
            "and the attached records should be considered before deciding the appropriate next step "
            "for this matter today. Reason: Payment differs from EOB."
        ),
        "expected_findings": {"LONG_SENTENCE"},
    },
    {
        "case_id": "configured_tone_term",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB. The payer promises guaranteed approval."
        ),
        "expected_findings": {"CONFIGURED_TONE_TERM"},
    },
    {
        "case_id": "incorrect_unconfigured_terminology",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB. The CERT-REV automatic reversal guarantees approval."
        ),
        "expected_findings": {"UNCONFIGURED_TERMINOLOGY"},
    },
    {
        "case_id": "incomplete_dispute_context",
        "payload": _payload(
            "Please review claim CLM-SYN-B. The record does not identify the provider, service date, or reason.",
            dispute={
                "id": "PD-SYNTH-B",
                "claimId": "CLM-SYN-B",
                "provider": None,
                "serviceDate": None,
                "reason": None,
            },
        ),
        "expected_findings": {"MISSING_INFORMATION"},
    },
    {
        "case_id": "multiple_findings",
        "payload": _payload(
            "The claim CLM-SYNTH-A for North Care on 2026-03-10 is fully reconciled, payment passed, "
            "all evidence is complete, the payer owes $777.00, guaranteed approval is appropriate, "
            "and we ask the decision-maker to finalize this matter promptly.",
            payment_status="FAILED",
            evidence_status="INCOMPLETE",
        ),
        "expected_findings": {
            "MISSING_INFORMATION",
            "UNSUPPORTED_NUMERIC",
            "CONTRADICTION",
            "LONG_SENTENCE",
            "CONFIGURED_TONE_TERM",
        },
    },
    {
        "case_id": "number_reused_from_unrelated_context",
        "payload": _payload(
            "The payer paid $500.00 to North Care for claim CLM-SYNTH-A on 2026-03-10. "
            "Reason: Payment differs from EOB."
        ),
        "expected_findings": {"UNSUPPORTED_NUMERIC"},
    },
    {
        "case_id": "second_configured_check_pass",
        "payload": _payload(
            "Claim CLM-SYNTH-A, North Care, 2026-03-10. "
            "Reason: Payment differs from EOB. Please review the available documentation before deciding next steps.",
            reconciliation_status="RECONCILED",
            payment_status="PASSED",
            evidence_status="READY",
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "negated_configured_tone_term",
        "payload": _payload(
            "Please do not use the phrase guaranteed approval; it is not an outcome commitment. "
            "Claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB."
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "negated_contradiction_phrase",
        "payload": _payload(
            "Claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB. Do not state that the claim is fully reconciled; "
            "discrepancies remain."
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "nonclaim_section_number",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "Reason: Payment differs from EOB. Consult section 7 for the review procedure."
        ),
        "expected_findings": set(),
    },
    {
        "case_id": "semantic_reason_paraphrase",
        "payload": _payload(
            "Please review claim CLM-SYNTH-A for North Care on 2026-03-10. "
            "The billed total and EOB payment do not match."
        ),
        "expected_findings": set(),
    },
)


_RULES = (
    "MISSING_INFORMATION",
    "UNSUPPORTED_NUMERIC",
    "CONTRADICTION",
    "AMBIGUOUS_WORDING",
    "LONG_SENTENCE",
    "CONFIGURED_TONE_TERM",
    "UNCONFIGURED_TERMINOLOGY",
)


def _actual_findings(result):
    sentence_check = next(
        (
            check
            for check in result.evaluated_checks
            if check.get("rule_id") == "MAX_SENTENCE_WORDS"
        ),
        {},
    )
    return {
        "MISSING_INFORMATION": bool(result.missing_information),
        "UNSUPPORTED_NUMERIC": bool(result.unsupported_statements),
        "CONTRADICTION": bool(result.contradictions),
        "AMBIGUOUS_WORDING": bool(result.ambiguous_statements),
        "LONG_SENTENCE": (
            sentence_check.get("sentences_within_limit", 0)
            < sentence_check.get("sentences_checked", 0)
        ),
        "CONFIGURED_TONE_TERM": result.tone_assessment == "REVIEW_TERMS_FOUND",
        "UNCONFIGURED_TERMINOLOGY": False,
    }


def _metrics(expected, actual):
    true_positive = sum(expected and actual for expected, actual in zip(expected, actual, strict=True))
    false_positive = sum(not expected and actual for expected, actual in zip(expected, actual, strict=True))
    false_negative = sum(expected and not actual for expected, actual in zip(expected, actual, strict=True))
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
    return precision, recall, f1, true_positive, false_positive, false_negative


class CommunicationQualityBenchmarkTests(unittest.TestCase):
    def test_independently_labeled_synthetic_benchmark(self):
        labels_by_rule = {rule: [] for rule in _RULES}
        predictions_by_rule = {rule: [] for rule in _RULES}

        self.assertEqual(len(BENCHMARK_CASES), 18)
        for case in BENCHMARK_CASES:
            result = evaluate_communication_quality(case["payload"])
            CommunicationQualityResult.model_validate(result.model_dump())
            actual = _actual_findings(result)
            expected = case["expected_findings"]

            self.assertEqual(result.original_draft, case["payload"]["communication_draft"])
            self.assertTrue(result.human_review_required)
            self.assertEqual(result.communication_status, "REVIEW_REQUIRED")
            for rule in _RULES:
                labels_by_rule[rule].append(rule in expected)
                predictions_by_rule[rule].append(actual[rule])
            print(
                case["case_id"],
                "expected=",
                sorted(expected),
                "actual=",
                sorted(rule for rule, detected in actual.items() if detected),
            )

        for rule in _RULES:
            metrics = _metrics(labels_by_rule[rule], predictions_by_rule[rule])
            print(
                rule,
                "precision/recall/F1=",
                tuple(None if value is None else round(value, 4) for value in metrics[:3]),
                "TP/FP/FN=",
                metrics[3:],
            )

        self.assertEqual(
            _metrics(
                labels_by_rule["UNSUPPORTED_NUMERIC"],
                predictions_by_rule["UNSUPPORTED_NUMERIC"],
            )[3:],
            (3, 0, 0),
        )
        self.assertEqual(
            _metrics(
                labels_by_rule["AMBIGUOUS_WORDING"],
                predictions_by_rule["AMBIGUOUS_WORDING"],
            )[3:],
            (1, 0, 0),
        )
        self.assertEqual(
            _metrics(
                labels_by_rule["UNCONFIGURED_TERMINOLOGY"],
                predictions_by_rule["UNCONFIGURED_TERMINOLOGY"],
            )[3:],
            (0, 0, 1),
        )


if __name__ == "__main__":
    unittest.main()
