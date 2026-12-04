import os
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.app.modules.payer_preidr.agents.evidence_readiness_agent import (
    EvidenceReadinessAgent,
)
from backend.app.modules.payer_preidr.schemas.agent_results import (
    EvidenceReadinessInput,
    EvidenceReadinessResult,
)
from backend.app.modules.payer_preidr.services.evidence_readiness_service import (
    evaluate_evidence_readiness,
    load_evidence_rules,
)


def _payload(**overrides):
    payload = {
        "dispute": {"id": "PD-1", "claimType": "professional"},
        "document_result": {
            "filename": "claim-eob.txt",
            "document_type": "EOB",
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
            "extracted_fields": {"claim_id": "CLM-1", "billed_amount": "100.00"},
            "field_evidence": {"claim_id": "Claim number: CLM-1"},
            "review_reasons": [],
            "validation_errors": [],
            "conflicts": [],
            "recommended_actions": [],
        },
        "reconciliation_result": {
            "status": "RECONCILED",
            "review_required": False,
            "comparisons": {"claim_id": {"status": "MATCH"}},
        },
        "validation_result": {"status": "VALID", "review_required": False},
        "payment_validation_result": {
            "status": "PASSED",
            "review_required": False,
            "recommended_actions": [],
        },
        "evidence_rules": {"professional": ["EOB"]},
    }
    payload.update(overrides)
    return payload


class EvidenceReadinessAgentTests(unittest.TestCase):
    def test_assesses_configured_evidence_and_preserves_source_traceability(self):
        result = EvidenceReadinessAgent().assess(_payload())

        self.assertEqual(result["agent_id"], "PY-09")
        self.assertEqual(result["readiness_status"], "READY")
        self.assertEqual(result["missing_evidence"], [])
        self.assertEqual(result["evidence_score"], None)
        self.assertEqual(result["source_references"][0]["filename"], "claim-eob.txt")
        self.assertIn(
            "Claim number: CLM-1",
            [reference.get("evidence") for reference in result["source_references"]],
        )
        EvidenceReadinessResult.model_validate(result)

    def test_missing_configured_document_is_incomplete_not_inconclusive(self):
        result = evaluate_evidence_readiness(
            _payload(evidence_rules={"professional": ["EOB", "CLAIM_FORM"]})
        )

        self.assertEqual(result.readiness_status, "INCOMPLETE")
        self.assertEqual(result.missing_evidence, ["CLAIM_FORM"])
        self.assertEqual(result.inconclusive_evidence, [])

    def test_absent_document_is_missing_evidence_not_reported_review(self):
        result = evaluate_evidence_readiness(
            _payload(document_result={})
        )

        self.assertEqual(result.readiness_status, "INCOMPLETE")
        self.assertEqual(result.missing_evidence, ["EOB"])
        self.assertEqual(result.inconclusive_evidence, [])
        self.assertFalse(result.review_required)

    def test_present_but_uncertain_document_requires_review_not_missing_evidence(self):
        document = {
            **_payload()["document_result"],
            "status": "NEEDS_REVIEW",
            "review_required": True,
            "review_reasons": ["Missing critical field: Claim ID."],
        }
        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertEqual(result.missing_evidence, [])
        self.assertTrue(result.inconclusive_evidence)
        self.assertTrue(result.missing_information)

    def test_present_required_document_with_empty_extraction_cannot_be_ready(self):
        document = {
            **_payload()["document_result"],
            "extracted_fields": {},
            "field_evidence": {},
        }
        result = EvidenceReadinessAgent().assess(
            _payload(document_result=document)
        )

        self.assertEqual(result["readiness_status"], "REVIEW_REQUIRED")
        self.assertTrue(result["review_required"])
        self.assertEqual(result["missing_evidence"], [])
        self.assertIn(
            "No usable information was extracted from the document.",
            result["missing_information"],
        )
        self.assertIn(
            "EVIDENCE_CONTENT_INCOMPLETE",
            [finding["code"] for finding in result["findings"]],
        )
        EvidenceReadinessResult.model_validate(result)

    def test_present_but_unreadable_document_is_not_reported_as_usable(self):
        document = {
            "document_id": "doc-unreadable-09",
            "filename": "unreadable-eob.pdf",
            "document_type": "EOB",
            "status": "EXTRACTION_FAILED",
            "extracted_fields": {},
        }

        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertEqual(result.missing_evidence, [])
        self.assertEqual(
            result.available_evidence[0]["usability_status"],
            "REQUIRES_REVIEW",
        )
        self.assertEqual(
            result.source_references[0]["document_id"],
            "doc-unreadable-09",
        )

    def test_partial_extraction_uses_py02_missing_field_reasons(self):
        document = {
            **_payload()["document_result"],
            "extracted_fields": {"claim_id": "CLM-1"},
            "review_reasons": [
                "Missing critical field(s): Date of Service, Billed Amount."
            ],
            "review_required": False,
        }
        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertTrue(result.review_required)
        self.assertIn(
            "Missing critical field(s): Date of Service, Billed Amount.",
            result.missing_information,
        )
        self.assertTrue(result.inconclusive_evidence)

    def test_multiple_requirements_report_missing_document_and_incomplete_content(self):
        document = {
            **_payload()["document_result"],
            "extracted_fields": {},
            "field_evidence": {},
        }
        result = evaluate_evidence_readiness(
            _payload(
                document_result=document,
                evidence_rules={"professional": ["EOB", "CLAIM_FORM"]},
            )
        )

        self.assertEqual(result.readiness_status, "INCOMPLETE")
        self.assertTrue(result.review_required)
        self.assertEqual(result.missing_evidence, ["CLAIM_FORM"])
        self.assertIn(
            "No usable information was extracted from the document.",
            result.missing_information,
        )

    def test_document_conflicts_require_review_and_are_explained(self):
        document = {
            **_payload()["document_result"],
            "conflicts": ["Billed amount has conflicting extracted values."],
        }
        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertTrue(result.review_required)
        self.assertEqual(
            result.conflicting_evidence[0]["description"],
            "Billed amount has conflicting extracted values.",
        )

    def test_invalid_extracted_evidence_requires_review_and_is_reported(self):
        document = {
            **_payload()["document_result"],
            "validation_errors": ["Billed amount is not a valid decimal."],
        }
        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertTrue(result.review_required)
        self.assertIn(
            "Billed amount is not a valid decimal.",
            result.missing_information,
        )
        self.assertIn(
            "INVALID_EXTRACTED_EVIDENCE",
            [finding["code"] for finding in result.findings],
        )

    def test_unknown_document_type_cannot_satisfy_configured_requirement(self):
        document = {
            **_payload()["document_result"],
            "document_type": "UNKNOWN",
            "review_required": True,
            "review_reasons": ["Document type is unknown."],
        }
        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "INCOMPLETE")
        self.assertTrue(result.review_required)
        self.assertEqual(result.missing_evidence, ["EOB"])
        self.assertTrue(result.inconclusive_evidence)

    def test_no_applicable_rules_does_not_claim_readiness_or_score(self):
        result = evaluate_evidence_readiness(
            _payload(evidence_rules={})
        )

        self.assertEqual(result.readiness_status, "NOT_ASSESSED")
        self.assertIsNone(result.evidence_score)
        self.assertEqual(
            result.findings[0]["code"],
            "EVIDENCE_RULES_NOT_CONFIGURED",
        )
        self.assertEqual(result.evidence_rule_source, "NOT_CONFIGURED")

    def test_graph_uses_labeled_demo_rules_only_when_no_configuration_exists(self):
        payload = _payload()
        payload.pop("evidence_rules")
        with patch.dict(os.environ, {}, clear=True):
            rules = load_evidence_rules()
            result = EvidenceReadinessAgent().assess(payload)

        self.assertEqual(rules["professional"], ["EOB"])
        self.assertEqual(result["evidence_rule_source"], "SYNTHETIC_DEMO")
        self.assertEqual(result["readiness_status"], "READY")
        self.assertTrue(
            any(
                finding["code"] == "SYNTHETIC_DEMO_EVIDENCE_RULES"
                for finding in result["findings"]
            )
        )

    def test_unconfigured_rules_with_upstream_conflict_require_review(self):
        result = evaluate_evidence_readiness(
            _payload(
                evidence_rules={},
                reconciliation_result={
                    "status": "DISCREPANCIES_FOUND",
                    "review_required": True,
                    "comparisons": {"paid_amount": {"status": "MISMATCH"}},
                },
            )
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertTrue(result.review_required)

    def test_upstream_conflict_is_exposed_as_review_finding(self):
        reconciliation = {
            "status": "DISCREPANCIES_FOUND",
            "review_required": True,
            "comparisons": {"billed_amount": {"status": "MISMATCH"}},
        }
        result = evaluate_evidence_readiness(
            _payload(reconciliation_result=reconciliation)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertEqual(
            result.conflicting_evidence[0]["field"],
            "billed_amount",
        )

    def test_py03_missing_document_finding_is_distinct_and_preserves_evidence(self):
        reconciliation = {
            "status": "DISCREPANCIES_FOUND",
            "review_required": False,
            "comparisons": {
                "paid_amount": {
                    "status": "NOT_AVAILABLE",
                    "reconciliation_status": "MISSING_IN_DOCUMENT",
                    "claim_value": "100.00",
                    "document_value": None,
                    "explanation": "The document does not provide a paid amount.",
                    "evidence": [{"snippet": "Payment section is blank."}],
                    "source_document": "claim-eob.txt",
                }
            },
        }

        result = evaluate_evidence_readiness(
            _payload(reconciliation_result=reconciliation)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertEqual(result.conflicting_evidence, [])
        finding = next(
            finding
            for finding in result.findings
            if finding.get("code") == "RECONCILIATION_INFORMATION_MISSING"
        )
        self.assertEqual(
            finding["explanation"],
            "The document does not provide a paid amount.",
        )
        self.assertEqual(
            finding["evidence"],
            [{"snippet": "Payment section is blank."}],
        )
        self.assertIn(
            "Provide supporting-document information for paid_amount.",
            result.recommended_actions,
        )

    def test_py02_structured_conflict_and_document_provenance_are_preserved(self):
        document = {
            **_payload()["document_result"],
            "document_id": "doc-synthetic-09",
            "field_conflicts": [
                {
                    "field_name": "billed_amount",
                    "candidate_values": ["100.00", "110.00"],
                    "candidates": [
                        {
                            "raw_value": "100.00",
                            "source_snippet": "Total billed: $100.00",
                            "location": {"page": 1},
                        },
                        {
                            "raw_value": "110.00",
                            "source_snippet": "Corrected total billed: $110.00",
                            "location": {"page": 2},
                        },
                    ],
                }
            ],
        }

        result = evaluate_evidence_readiness(
            _payload(document_result=document)
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        conflict = result.conflicting_evidence[0]
        self.assertEqual(conflict["field_name"], "billed_amount")
        self.assertEqual(conflict["candidate_values"], ["100.00", "110.00"])
        self.assertEqual(
            result.source_references[0]["document_id"],
            "doc-synthetic-09",
        )
        self.assertIn(
            "Corrected total billed: $110.00",
            [
                reference.get("evidence")
                for reference in result.source_references
            ],
        )

    def test_upstream_validation_and_payment_findings_are_actionable(self):
        result = evaluate_evidence_readiness(
            _payload(
                validation_result={
                    "status": "INVALID",
                    "review_required": False,
                    "issues": [
                        {
                            "rule_id": "validation.amount_format",
                            "field": "billedAmount",
                            "severity": "ERROR",
                            "message": "Billed amount could not be validated.",
                            "dispute_value": "invalid",
                        }
                    ],
                },
                payment_validation_result={
                    "status": "REVIEW_REQUIRED",
                    "review_required": False,
                    "findings": [
                        {
                            "field": "paid_amount",
                            "message": "Payment amount needs manual review.",
                            "source_reference": "claim-eob.txt",
                        }
                    ],
                },
            )
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        validation_finding = next(
            finding
            for finding in result.findings
            if finding.get("source_agent") == "PY-04"
        )
        payment_finding = next(
            finding
            for finding in result.findings
            if finding.get("source_agent") == "PY-06"
        )
        self.assertEqual(
            validation_finding["message"],
            "Billed amount could not be validated.",
        )
        self.assertEqual(
            payment_finding["message"],
            "Payment amount needs manual review.",
        )
        self.assertEqual(result.conflicting_evidence, [])

    def test_collection_supports_multiple_types_and_documents_of_same_type(self):
        documents = [
            {
                **_payload()["document_result"],
                "document_id": "doc-eob-1",
                "classification_confidence": 0.91,
            },
            {
                **_payload()["document_result"],
                "document_id": "doc-eob-2",
                "filename": "second-eob.txt",
                "extracted_fields": {"paid_amount": "80.00"},
            },
            {
                **_payload()["document_result"],
                "document_id": "doc-claim-1",
                "filename": "claim-form.txt",
                "document_type": "CLAIM_FORM",
                "extracted_fields": {"claim_id": "CLM-1"},
            },
        ]
        result = evaluate_evidence_readiness(
            _payload(
                document_result=documents[0],
                document_results=documents,
                evidence_rules={"professional": ["EOB", "CLAIM_FORM"]},
            )
        )

        self.assertEqual(result.readiness_status, "READY")
        self.assertEqual(len(result.available_evidence), 3)
        self.assertEqual(
            [item["document_id"] for item in result.available_evidence],
            ["doc-eob-1", "doc-eob-2", "doc-claim-1"],
        )
        self.assertEqual(
            result.available_evidence[0]["classification_confidence"],
            0.91,
        )
        self.assertIn("second-eob.txt", [ref.get("filename") for ref in result.source_references])

    def test_empty_collection_reports_configured_missing_evidence(self):
        result = evaluate_evidence_readiness(
            _payload(document_results=[], evidence_rules={"professional": ["EOB"]})
        )

        self.assertEqual(result.readiness_status, "INCOMPLETE")
        self.assertEqual(result.missing_evidence, ["EOB"])
        self.assertFalse(result.review_required)

    def test_malformed_individual_document_does_not_hide_valid_documents(self):
        valid_document = {
            **_payload()["document_result"],
            "document_id": "doc-valid",
        }
        result = evaluate_evidence_readiness(
            _payload(
                document_results=[valid_document, None],
                evidence_rules={"professional": ["EOB"]},
            )
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertEqual(len(result.available_evidence), 2)
        self.assertEqual(
            result.available_evidence[1]["classification_status"],
            "INVALID_RESULT",
        )
        self.assertTrue(
            any(finding.get("code") == "INVALID_DOCUMENT_RESULT" for finding in result.findings)
        )

    def test_duplicate_upload_is_flagged_and_not_counted_as_an_additional_type(self):
        first = {
            **_payload()["document_result"],
            "document_id": "doc-first",
            "upload_sha256": "same-content",
        }
        duplicate = {
            **_payload()["document_result"],
            "document_id": "doc-duplicate",
            "filename": "copy.txt",
            "upload_sha256": "same-content",
        }
        result = evaluate_evidence_readiness(
            _payload(
                document_results=[first, duplicate],
                evidence_rules={"professional": ["EOB"]},
            )
        )

        self.assertEqual(result.readiness_status, "READY")
        self.assertEqual(result.available_evidence[1]["usability_status"], "DUPLICATE")
        self.assertEqual(result.available_evidence[1]["duplicate_of"], "doc-first")
        self.assertTrue(
            any(
                finding.get("code") == "DUPLICATE_DOCUMENT_UPLOAD"
                for finding in result.findings
            )
        )

    def test_conflicting_cross_document_values_are_unconfirmed_and_require_review(self):
        first = {
            **_payload()["document_result"],
            "document_id": "doc-one",
            "extracted_fields": {"claim_id": "CLM-1"},
        }
        second = {
            **_payload()["document_result"],
            "document_id": "doc-two",
            "filename": "other-eob.txt",
            "extracted_fields": {"claim_id": "CLM-2"},
        }
        result = evaluate_evidence_readiness(
            _payload(
                document_results=[first, second],
                evidence_rules={"professional": ["EOB"]},
            )
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        conflict = next(
            item
            for item in result.conflicting_evidence
            if item.get("code") == "CROSS_DOCUMENT_FIELD_CONFLICT"
        )
        self.assertEqual(conflict["candidate_values"], ["CLM-1", "CLM-2"])
        self.assertEqual(
            result.available_evidence[0]["unconfirmed_fields"],
            ["claim_id"],
        )
        self.assertEqual(
            result.available_evidence[1]["unconfirmed_fields"],
            ["claim_id"],
        )

    def test_collection_preserves_upstream_findings_and_no_rule_behavior(self):
        document = _payload()["document_result"]
        result = evaluate_evidence_readiness(
            _payload(
                document_results=[document],
                evidence_rules={},
                reconciliation_result={
                    "status": "DISCREPANCIES_FOUND",
                    "review_required": True,
                    "comparisons": {
                        "claim_id": {
                            "status": "MISMATCH",
                            "claim_value": "CLM-1",
                            "document_value": "CLM-2",
                        }
                    },
                },
                validation_result={
                    "status": "INVALID",
                    "review_required": True,
                    "issues": [{"rule_id": "PY04.test", "message": "Invalid field."}],
                },
                payment_validation_result={
                    "status": "REVIEW_REQUIRED",
                    "review_required": True,
                    "findings": [{"message": "Payment needs review."}],
                },
            )
        )

        self.assertEqual(result.readiness_status, "REVIEW_REQUIRED")
        self.assertTrue(any(finding.get("source_agent") == "PY-03" for finding in result.conflicting_evidence))
        self.assertTrue(any(finding.get("source_agent") == "PY-04" for finding in result.findings))
        self.assertTrue(any(finding.get("source_agent") == "PY-06" for finding in result.findings))

    def test_collection_without_applicable_rule_remains_not_assessed(self):
        result = evaluate_evidence_readiness(
            _payload(document_results=[_payload()["document_result"]], evidence_rules={})
        )

        self.assertEqual(result.readiness_status, "NOT_ASSESSED")
        self.assertFalse(result.review_required)
        self.assertIsNone(result.evidence_score)

    def test_invalid_inputs_and_configuration_are_rejected(self):
        with self.assertRaises(ValidationError):
            EvidenceReadinessInput.model_validate({"dispute": []})
        with self.assertRaises(ValueError):
            load_evidence_rules("{not-json")
        with self.assertRaises(ValueError):
            load_evidence_rules('{"professional":"EOB"}')

    def test_invalid_extracted_fields_shape_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_evidence_readiness(
                _payload(
                    document_result={
                        **_payload()["document_result"],
                        "extracted_fields": [],
                    }
                )
            )


if __name__ == "__main__":
    unittest.main()
