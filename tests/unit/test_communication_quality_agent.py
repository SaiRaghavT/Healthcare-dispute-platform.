import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.app.modules.payer_preidr.agents.communication_quality_agent import (
    CommunicationQualityAgent,
)
from backend.app.modules.payer_preidr.schemas.agent_results import (
    CommunicationQualityInput,
    CommunicationQualityResult,
)
from backend.app.modules.payer_preidr.services.communication_quality_service import (
    evaluate_communication_quality,
    load_communication_quality_config,
)


def _payload(**overrides):
    payload = {
        "dispute": {
            "id": "PD-1",
            "claimId": "CLM-1",
            "provider": "Example Provider",
            "serviceDate": "2026-10-15",
            "reason": "Billed amount differs from the EOB.",
        },
        "reconciliation_result": {
            "status": "DISCREPANCIES_FOUND",
            "comparisons": {},
        },
        "validation_result": {"status": "VALID"},
        "payment_validation_result": {"status": "PASSED"},
        "evidence_readiness_result": {"readiness_status": "READY"},
    }
    payload.update(overrides)
    return payload


class CommunicationQualityAgentTests(unittest.TestCase):
    def test_no_draft_is_a_deterministic_non_error_result(self):
        result = CommunicationQualityAgent().evaluate(_payload())

        self.assertEqual(result["agent_id"], "PY-10")
        self.assertEqual(result["communication_status"], "NO_DRAFT")
        self.assertIsNone(result["generated_draft"])
        self.assertFalse(result["human_review_required"])
        CommunicationQualityResult.model_validate(result)

    def test_original_is_preserved_and_unsupported_numbers_are_flagged(self):
        original = "We request review for CLM-1. The claim is for $999.99."
        result = evaluate_communication_quality(
            _payload(communication_draft=original)
        )

        self.assertEqual(result.original_draft, original)
        self.assertTrue(result.human_review_required)
        self.assertEqual(
            result.unsupported_statements[0]["value"],
            "$999.99",
        )

    def test_generated_draft_is_grounded_and_requires_human_review(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft="Original draft text.",
                reconciliation_result={
                    "status": "DISCREPANCIES_FOUND",
                    "comparisons": {
                        "claim_id": {
                            "status": "MATCH",
                            "claim_value": "CLM-1",
                            "document_value": "CLM-1",
                        },
                        "service_date": {
                            "status": "MATCH",
                            "claim_value": "2026-10-15",
                            "document_value": "2026-10-15",
                        },
                    },
                },
                generate_communication_draft=True,
            )
        )

        self.assertEqual(result.original_draft, "Original draft text.")
        self.assertIn("CLM-1", result.generated_draft)
        self.assertIn("DISCREPANCIES_FOUND", result.generated_draft)
        self.assertTrue(result.human_review_required)

    def test_generated_draft_omits_conflicted_facts_and_marks_them_for_review(self):
        result = evaluate_communication_quality(
            _payload(
                generate_communication_draft=True,
                reconciliation_result={
                    "status": "DISCREPANCIES_FOUND",
                    "comparisons": {
                        "claim_id": {
                            "status": "MISMATCH",
                            "reconciliation_status": "MISMATCH",
                            "claim_value": "CLM-1",
                            "document_value": "CLM-2",
                            "explanation": "Claim identifiers do not match.",
                            "source_document": "eob.txt",
                            "evidence": [{"snippet": "Claim number: CLM-2"}],
                        }
                    },
                },
            )
        )

        self.assertNotIn("CLM-1", result.generated_draft)
        self.assertNotIn("CLM-2", result.generated_draft)
        self.assertIn("[requires human review]", result.generated_draft)
        self.assertTrue(
            any(
                finding.get("source_agent") == "PY-03"
                for finding in result.upstream_findings
            )
        )
        self.assertTrue(result.human_review_required)

    def test_generated_draft_omits_fields_rejected_by_py04(self):
        result = evaluate_communication_quality(
            _payload(
                generate_communication_draft=True,
                validation_result={
                    "status": "INVALID",
                    "issues": [
                        {
                            "field": "claimId",
                            "severity": "ERROR",
                            "message": "Claim identifier format is invalid.",
                        }
                    ],
                },
                reconciliation_result={
                    "status": "RECONCILED",
                    "comparisons": {
                        "claim_id": {
                            "status": "MATCH",
                            "claim_value": "CLM-1",
                            "document_value": "CLM-1",
                        },
                        "service_date": {
                            "status": "MATCH",
                            "claim_value": "2026-10-15",
                            "document_value": "2026-10-15",
                        },
                    },
                },
            )
        )

        self.assertNotIn("CLM-1", result.generated_draft)
        self.assertIn("Claim ID: [requires human review]", result.generated_draft)
        self.assertIn("claimId", result.missing_information)

    def test_generated_draft_marks_missing_values_for_human_completion(self):
        result = evaluate_communication_quality(
            _payload(
                dispute={
                    "claimId": None,
                    "provider": None,
                    "serviceDate": None,
                    "reason": None,
                },
                generate_communication_draft=True,
            )
        )

        self.assertIn("[requires completion]", result.generated_draft)
        self.assertNotIn("None", result.generated_draft)
        self.assertTrue(result.missing_information)
        self.assertTrue(result.human_review_required)

    def test_generated_draft_does_not_repeat_intake_default_as_a_case_reason(self):
        result = evaluate_communication_quality(
            _payload(
                dispute={
                    "claimId": None,
                    "provider": "Example Provider",
                    "serviceDate": None,
                    "reason": "New dispute intake",
                },
                generate_communication_draft=True,
            )
        )

        self.assertNotIn("New dispute intake", result.generated_draft)
        self.assertIn("Reason provided: [requires completion]", result.generated_draft)

    def test_unsupported_claim_identifiers_dates_and_financial_amounts_are_flagged(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "Claim ID CLM-999 has service date 2027-01-03. "
                    "The billed amount is $999.99."
                ),
                reconciliation_result={
                    "status": "RECONCILED",
                    "comparisons": {
                        "claim_id": {
                            "status": "MATCH",
                            "claim_value": "CLM-1",
                            "document_value": "CLM-1",
                        },
                        "service_date": {
                            "status": "MATCH",
                            "claim_value": "2026-10-15",
                            "document_value": "2026-10-15",
                        },
                        "billed_amount": {
                            "status": "MATCH",
                            "claim_value": "100.00",
                            "document_value": "100.00",
                        },
                    },
                },
            )
        )

        unsupported_kinds = {
            finding["kind"] for finding in result.unsupported_statements
        }
        self.assertIn("UNSUPPORTED_CLAIM_IDENTIFIER", unsupported_kinds)
        self.assertIn("UNSUPPORTED_DATE", unsupported_kinds)
        self.assertIn("POTENTIALLY_UNSUPPORTED_NUMERIC_CLAIM", unsupported_kinds)

    def test_conflicting_identifiers_inside_draft_are_detected(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "Claim ID CLM-1 is under review. The claim number is CLM-2."
                )
            )
        )
        self.assertTrue(
            any(
                finding.get("kind") == "CONFLICTING_CLAIM_IDENTIFIERS"
                for finding in result.contradictions
            )
        )

    def test_conflicting_service_dates_and_financial_amounts_are_detected(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "Service date: 2026-10-15. Service date: 2026-10-16. "
                    "The billed amount is $100.00. The billed amount is $110.00."
                ),
                dispute={
                    "claimId": "CLM-1",
                    "serviceDate": "2026-10-15",
                    "billedAmount": "100.00",
                },
            )
        )

        contradiction_kinds = {
            finding.get("kind") for finding in result.contradictions
        }
        self.assertIn("CONFLICTING_SERVICE_DATES", contradiction_kinds)
        self.assertIn("CONFLICTING_FINANCIAL_STATEMENTS", contradiction_kinds)

    def test_repeated_word_is_reported_as_a_limited_grammar_finding(self):
        result = evaluate_communication_quality(
            _payload(communication_draft="Please review review this claim.")
        )

        self.assertEqual(
            result.grammar_findings[0]["kind"],
            "REPEATED_WORD",
        )
        self.assertEqual(result.grammar_findings[0]["word"], "review")

    def test_grammar_checks_are_limited_and_suggest_corrections_separately(self):
        original = (
            "please recieve the the EOB\n"
            "Because the payer has not responded\n"
            "the claim are ready for review\n"
            "Please review the claim. Please review the claim."
        )
        result = evaluate_communication_quality(
            _payload(
                communication_draft=original,
                max_sentence_words=5,
            )
        )

        kinds = {finding["kind"] for finding in result.grammar_findings}
        self.assertTrue(
            {
                "POSSIBLE_SPELLING_ERROR",
                "REPEATED_WORD",
                "INCORRECT_CAPITALIZATION",
                "MISSING_PUNCTUATION",
                "INCOMPLETE_SENTENCE",
                "LONG_SENTENCE",
                "SUBJECT_VERB_AGREEMENT",
                "REPEATED_SENTENCE",
            }.issubset(kinds)
        )
        correction_kinds = {
            correction["kind"] for correction in result.suggested_corrections
        }
        self.assertIn("POSSIBLE_SPELLING_ERROR", correction_kinds)
        self.assertIn("REPEATED_WORD", correction_kinds)
        self.assertIn("SUBJECT_VERB_AGREEMENT", correction_kinds)
        self.assertEqual(result.original_draft, original)
        self.assertNotEqual(result.original_draft, "\n".join(
            correction["suggested_text"]
            for correction in result.suggested_corrections
        ))

    def test_tone_unclear_requests_and_inconsistent_terminology_are_flagged(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "Hey, you failed to review this claim, you incompetent idiot. "
                    "Please handle this ASAP. The payer and insurer must respond."
                )
            )
        )

        tone_kinds = {finding["kind"] for finding in result.tone_findings}
        self.assertIn("AGGRESSIVE_OR_ACCUSATORY", tone_kinds)
        self.assertIn("UNPROFESSIONAL_LANGUAGE", tone_kinds)
        self.assertIn("EXCESSIVELY_INFORMAL", tone_kinds)
        self.assertIn("INCONSISTENT_TERMINOLOGY", {
            finding["kind"] for finding in result.terminology_findings
        })
        self.assertTrue(
            any(
                finding["kind"] == "UNCLEAR_REQUEST"
                for finding in result.ambiguous_statements
            )
        )
        self.assertEqual(
            result.tone_assessment,
            "PROFESSIONALISM_REVIEW_REQUIRED",
        )

    def test_all_supported_templates_are_grounded_and_require_human_review(self):
        templates = {
            "GENERAL_REVIEW": "Please advise on the appropriate next steps.",
            "MISSING_INFORMATION": "information: [information to confirm]",
            "SUPPORTING_DOCUMENTATION": "supporting documentation: [supporting document types to confirm]",
            "CLAIM_PAYMENT_DISCREPANCY": "[requires human review]",
            "EVIDENCE_CLARIFICATION": "[evidence items to confirm]",
            "DISPUTE_STATUS": "[status to confirm]",
            "INTERNAL_REVIEWER_SUMMARY": "Internal reviewer summary; not approved for external use.",
        }
        for template, expected_text in templates.items():
            with self.subTest(template=template):
                result = evaluate_communication_quality(
                    _payload(
                        communication_template=template,
                        generate_communication_draft=True,
                        reconciliation_result={
                            "status": "DISCREPANCIES_FOUND",
                            "comparisons": {
                                "claim_id": {
                                    "status": "MISMATCH",
                                    "claim_value": "CLM-1",
                                    "document_value": "CLM-2",
                                },
                                "paid_amount": {
                                    "status": "MISMATCH",
                                    "claim_value": "100.00",
                                    "document_value": "200.00",
                                },
                            },
                        },
                        payment_validation_result={"status": "REVIEW_REQUIRED"},
                        evidence_readiness_result={
                            "readiness_status": "INCOMPLETE",
                            "missing_evidence": [],
                            "findings": [
                                {
                                    "code": "CROSS_DOCUMENT_FIELD_CONFLICT",
                                    "field_name": "paid_amount",
                                    "source_agent": "PY-02",
                                }
                            ],
                        },
                    )
                )

                self.assertEqual(result.template_used, template)
                self.assertIn(expected_text, result.generated_draft)
                self.assertTrue(result.human_review_required)
                self.assertNotIn("CLM-1", result.generated_draft)
                self.assertNotIn("CLM-2", result.generated_draft)
                self.assertNotIn("100.00", result.generated_draft)
                self.assertNotIn("200.00", result.generated_draft)

    def test_templates_use_document_and_field_placeholders_when_information_is_missing(self):
        result = evaluate_communication_quality(
            _payload(
                dispute={"claimId": None, "provider": None, "serviceDate": None},
                validation_result={
                    "status": "INCOMPLETE",
                    "issues": [
                        {
                            "field": "provider",
                            "severity": "ERROR",
                            "message": "Provider is missing.",
                        }
                    ],
                },
                evidence_readiness_result={
                    "readiness_status": "INCOMPLETE",
                    "missing_evidence": [],
                },
                communication_template="SUPPORTING_DOCUMENTATION",
                generate_communication_draft=True,
            )
        )

        self.assertIn("[requires human review]", result.generated_draft)
        self.assertIn("[supporting document types to confirm]", result.generated_draft)
        self.assertNotIn("None", result.generated_draft)
        self.assertTrue(result.human_review_required)

    def test_py09_collection_findings_and_references_are_preserved(self):
        references = [
            {
                "source_agent": "PY-02",
                "document_id": "doc-1",
                "filename": "claim-form.txt",
                "document_type": "CLAIM_FORM",
            },
            {
                "source_agent": "PY-02",
                "document_id": "doc-2",
                "filename": "eob.txt",
                "document_type": "EOB",
            },
        ]
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "The paid amount is $100.00 and the EOB is attached."
                ),
                generate_communication_draft=True,
                communication_template="EVIDENCE_CLARIFICATION",
                evidence_readiness_result={
                    "readiness_status": "INCOMPLETE",
                    "missing_evidence": ["EOB"],
                    "conflicting_evidence": [
                        {
                            "code": "CROSS_DOCUMENT_FIELD_CONFLICT",
                            "field_name": "paid_amount",
                            "source_agent": "PY-02",
                        }
                    ],
                    "findings": [
                        {
                            "code": "CROSS_DOCUMENT_FIELD_CONFLICT",
                            "field_name": "paid_amount",
                            "source_agent": "PY-02",
                        }
                    ],
                    "source_references": references,
                },
            )
        )

        py09_findings = [
            finding
            for finding in result.upstream_findings
            if finding.get("source_agent") == "PY-09"
        ]
        self.assertTrue(py09_findings)
        self.assertEqual(
            py09_findings[0]["source_references"],
            references,
        )
        self.assertIn("EOB", result.generated_draft)
        self.assertTrue(
            any("EOB" in item for item in result.missing_information)
        )
        self.assertTrue(
            any(
                finding.get("source_agent") == "PY-09"
                and finding.get("field") == "paid_amount"
                for finding in result.contradictions
            )
        )
        self.assertTrue(result.human_review_required)

    def test_upstream_findings_and_evidence_references_are_preserved(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "The claim is fully reconciled. The paid amount is $100.00. "
                    "The EOB is attached."
                ),
                reconciliation_result={
                    "status": "DISCREPANCIES_FOUND",
                    "comparisons": {
                        "claim_id": {
                            "status": "MISMATCH",
                            "claim_value": "CLM-1",
                            "document_value": "CLM-2",
                            "source_document": "eob.txt",
                            "evidence": [{"snippet": "Claim number: CLM-2"}],
                        }
                    },
                },
                validation_result={
                    "status": "INVALID",
                    "issues": [
                        {
                            "rule_id": "completeness.dispute.provider",
                            "field": "provider",
                            "severity": "ERROR",
                            "message": "Provider is missing.",
                        }
                    ],
                },
                payment_validation_result={
                    "status": "REVIEW_REQUIRED",
                    "issues": [
                        {
                            "field": "paid_amount",
                            "severity": "WARNING",
                            "message": "Payment requires review.",
                        }
                    ],
                },
                evidence_readiness_result={
                    "readiness_status": "INCOMPLETE",
                    "missing_evidence": ["EOB"],
                    "source_references": [
                        {"source_agent": "PY-02", "filename": "eob.txt"}
                    ],
                },
            )
        )

        self.assertEqual(
            {finding["source_agent"] for finding in result.upstream_findings},
            {"PY-03", "PY-04", "PY-06", "PY-09"},
        )
        py03_finding = next(
            finding
            for finding in result.upstream_findings
            if finding["source_agent"] == "PY-03"
        )
        self.assertEqual(py03_finding["source_document"], "eob.txt")
        self.assertEqual(
            py03_finding["evidence"],
            [{"snippet": "Claim number: CLM-2"}],
        )
        self.assertIn("provider", result.missing_information)
        self.assertTrue(
            any(
                finding.get("source_agent") == "PY-06"
                for finding in result.contradictions
            )
        )
        self.assertTrue(
            any(
                finding.get("source_agent") == "PY-09"
                for finding in result.contradictions
            )
        )
        self.assertTrue(result.human_review_required)

    def test_reason_codes_are_not_treated_as_verified_without_reference_support(self):
        references = [
            {"document_id": "doc-era", "filename": "era.txt", "page_number": 2}
        ]
        result = evaluate_communication_quality(
            _payload(
                communication_draft="CARC code: 45 and RARC: N1.",
                payment_validation_result={
                    "status": "REVIEW_REQUIRED",
                    "reason_codes": {
                        "CARC": {"codes": ["45"], "source_references": references},
                        "RARC": {"codes": ["N1"], "source_references": references},
                    },
                },
                validation_result={
                    "status": "REVIEW_REQUIRED",
                    "code_reference_status": {
                        "CARC": {
                            "codes": [{"code": "45", "status": "NOT_CONFIGURED"}]
                        },
                        "RARC": {
                            "codes": [{"code": "N1", "status": "REFERENCE_MATCH"}]
                        },
                    },
                },
                evidence_readiness_result={
                    "readiness_status": "REVIEW_REQUIRED",
                    "source_references": [
                        {
                            "source_agent": "PY-02",
                            "document_id": "doc-era",
                            "filename": "era.txt",
                        }
                    ],
                },
            )
        )

        kinds = {
            (item.get("kind"), item.get("code_system"), item.get("value"))
            for item in result.unsupported_statements
        }
        self.assertIn(("UNVERIFIED_REASON_CODE", "CARC", "45"), kinds)
        self.assertNotIn(("UNVERIFIED_REASON_CODE", "RARC", "N1"), kinds)
        self.assertEqual(
            result.source_references[0]["source_agent"],
            "PY-02",
        )
        self.assertTrue(
            any(
                reference.get("source_agent") == "PY-06"
                for reference in result.source_references
            )
        )

    def test_reason_code_absent_from_workflow_is_flagged_unsupported(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft="The CARC code is 97.",
                payment_validation_result={
                    "status": "PASSED",
                    "reason_codes": {"CARC": {"codes": ["45"]}},
                },
            )
        )

        self.assertTrue(
            any(
                finding.get("kind") == "UNSUPPORTED_REASON_CODE"
                and finding.get("value") == "97"
                for finding in result.unsupported_statements
            )
        )

    def test_conflicts_and_configured_completeness_and_clarity_are_explained(self):
        result = evaluate_communication_quality(
            _payload(
                communication_draft=(
                    "The claim is fully reconciled despite the payer's record. Claim CLM-1."
                ),
                required_information=["claimId", "reason"],
                max_sentence_words=5,
                tone_review_terms=["fully reconciled"],
            )
        )

        self.assertEqual(result.completeness_score, 50.0)
        self.assertEqual(result.clarity_score, 50.0)
        self.assertEqual(result.missing_information, ["reason"])
        self.assertTrue(result.contradictions)
        self.assertEqual(result.tone_assessment, "REVIEW_TERMS_FOUND")
        self.assertTrue(result.evaluated_checks)

    def test_invalid_input_and_environment_config_are_rejected(self):
        with self.assertRaises(ValidationError):
            CommunicationQualityInput.model_validate({"dispute": []})
        with patch.dict(
            "os.environ",
            {
                "PY10_REQUIRED_INFORMATION_JSON": "not-json",
                "PY10_TONE_REVIEW_TERMS_JSON": "[]",
                "PY10_MAX_SENTENCE_WORDS": "40",
            },
        ):
            with self.assertRaises(ValueError):
                load_communication_quality_config()


if __name__ == "__main__":
    unittest.main()
