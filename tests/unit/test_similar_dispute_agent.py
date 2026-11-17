import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.app.modules.payer_preidr.agents.similar_dispute_agent import (
    SimilarDisputeAgent,
)
from backend.app.modules.payer_preidr.schemas.agent_results import SimilarDisputeInput
from backend.app.modules.payer_preidr.services.similar_dispute_service import (
    find_similar_disputes,
    load_similarity_config,
)


ORGANIZATION_ID = "00000000-0000-0000-0000-000000000001"


def _current(**overrides):
    dispute = {
        "id": "PD-CURRENT",
        "claimId": "CLM-CURRENT",
        "claimType": "professional",
        "provider": "Example Provider",
        "serviceDate": "2026-10-15",
        "billedAmount": "500.00",
        "reason": "Billed amount differs from the EOB payment.",
        "claim": {
            "diagnosisCodes": ["M54.5", "R51"],
            "procedureCodes": ["99213"],
        },
    }
    payload = {
        "dispute": dispute,
        "reconciliation_result": {"status": "DISCREPANCIES_FOUND"},
        "payment_validation_result": {"status": "REVIEW_REQUIRED"},
        "evidence_readiness_result": {"readiness_status": "REVIEW_REQUIRED"},
    }
    if "dispute" in overrides:
        payload["dispute"] = overrides.pop("dispute")
    payload.update(overrides)
    return payload


def _candidate(**overrides):
    candidate = {
        "id": "PD-HIST-1",
        "claim_id": "CLM-HIST-1",
        "claim_type": "professional",
        "provider": "Example Provider",
        "service_date": "2026-09-10",
        "billed_amount": "500.00",
        "reason": "Billed amount differs from EOB payment.",
        "current_stage": "RECONCILIATION",
        "status": "OPEN",
        "claim": {
            "diagnosisCodes": ["M54.5"],
            "procedureCodes": ["99213"],
        },
    }
    candidate.update(overrides)
    return candidate


class SimilarDisputeAgentTests(unittest.TestCase):
    def test_ranks_explainable_matches_without_calibrated_confidence(self):
        payload = _current(
            historical_disputes=[
                _candidate(),
                _candidate(
                    id="PD-HIST-2",
                    provider="Different Provider",
                    claim_type="institutional",
                    reason="Distinct diagnosis documentation issue.",
                    claim={"diagnosisCodes": ["S99.9"]},
                ),
            ]
        )
        result = find_similar_disputes(payload)

        self.assertEqual(result.status, "MATCHES_FOUND")
        self.assertEqual(result.similar_disputes[0]["dispute_id"], "PD-HIST-1")
        self.assertIn(
            "provider",
            [
                attribute["attribute"]
                for attribute in result.similar_disputes[0]["matching_attributes"]
            ],
        )
        self.assertIsNone(result.confidence)
        self.assertEqual(
            result.similarity_scores[0],
            result.similar_disputes[0]["similarity_score"],
        )
        self.assertTrue(result.similar_disputes[0]["explanation"])
        self.assertNotIn("claim_id", result.similar_disputes[0])
        self.assertNotIn("member", result.similar_disputes[0])
        self.assertEqual(result.similar_disputes[0]["historical_status"], "OPEN")
        self.assertEqual(
            result.similar_disputes[0]["source"],
            "TENANT_SCOPED_POSTGRESQL_DISPUTES",
        )
        self.assertTrue(
            all(
                item["attribute"].replace("_", " ")
                in result.similar_disputes[0]["explanation"]
                for item in result.similar_disputes[0]["matching_attributes"]
            )
        )
        self.assertTrue(0 <= result.similar_disputes[0]["similarity_score"] <= 1)

    def test_generic_exact_attributes_alone_do_not_create_a_match(self):
        result = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "claimType": "professional",
                    "provider": "Common Clinic",
                    "reason": "",
                    "claim": {},
                },
                historical_disputes=[
                    {
                        "id": "PD-HIST-1",
                        "claim_type": "professional",
                        "provider": "Common Clinic",
                        "reason": "",
                        "claim": {},
                    }
                ],
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertEqual(result.similar_disputes, [])

    def test_same_claim_identifier_alone_is_not_similarity_evidence(self):
        result = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "claimId": "CLM-SHARED",
                    "reason": "",
                    "claim": {},
                },
                historical_disputes=[
                    {
                        "id": "PD-HIST-1",
                        "claim_id": "CLM-SHARED",
                        "reason": "",
                        "claim": {},
                    }
                ],
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")

    def test_duplicate_records_are_deduplicated_and_ties_are_stable(self):
        duplicate = _candidate()
        result = find_similar_disputes(
            _current(
                historical_disputes=[
                    _candidate(id="PD-HIST-2"),
                    duplicate,
                    dict(duplicate),
                ]
            )
        )

        self.assertEqual(
            [item["dispute_id"] for item in result.similar_disputes],
            ["PD-HIST-1", "PD-HIST-2"],
        )
        self.assertTrue(any("duplicate" in warning.casefold() for warning in result.data_warnings))

    def test_conflicting_duplicate_history_is_excluded(self):
        result = find_similar_disputes(
            _current(
                historical_disputes=[
                    _candidate(id="PD-HIST-DUP"),
                    _candidate(id="PD-HIST-DUP", provider="Different Provider"),
                ]
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertTrue(
            any(
                "conflicting duplicate" in warning.casefold()
                for warning in result.data_warnings
            )
        )

    def test_malformed_records_and_invalid_financial_values_are_reported(self):
        result = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "billedAmount": "1,2.00",
                    "reason": "",
                    "claim": {},
                },
                historical_disputes=[
                    "malformed historical record",
                    {"reason": "record without an identifier"},
                    {
                        "id": "PD-HIST-INVALID-AMOUNT",
                        "billed_amount": "1,2.00",
                        "reason": "",
                        "claim": {},
                    },
                ],
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertTrue(
            any("malformed" in warning.casefold() for warning in result.data_warnings)
        )
        self.assertTrue(
            any("identifier" in warning.casefold() for warning in result.data_warnings)
        )
        self.assertTrue(
            any("financial" in warning.casefold() for warning in result.data_warnings)
        )

    def test_py03_conflicting_value_is_not_used_for_similarity(self):
        result = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "billedAmount": "500.00",
                    "reason": "",
                    "claim": {},
                },
                reconciliation_result={
                    "status": "DISCREPANCIES_FOUND",
                    "comparisons": {
                        "billed_amount": {
                            "status": "MISMATCH",
                            "reconciliation_status": "MISMATCH",
                        }
                    },
                },
                historical_disputes=[
                    {
                        "id": "PD-HIST-1",
                        "billed_amount": "500.00",
                        "reason": "",
                        "claim": {},
                    }
                ],
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertIn("billed_amount", result.analysis_context["unreliable_similarity_attributes"])

    def test_py04_and_py06_findings_suppress_affected_similarity_attributes(self):
        current = {
            "id": "PD-CURRENT",
            "provider": "Example Provider",
            "billedAmount": "500.00",
            "reason": "Required authorization was missing from submitted records.",
            "claim": {},
        }
        historical = {
            "id": "PD-HIST-1",
            "provider": "Example Provider",
            "billed_amount": "500.00",
            "reason": "Required authorization was missing from submitted records.",
            "claim": {},
        }
        findings = (
            {
                "validation_result": {
                    "status": "INVALID",
                    "issues": [
                        {
                            "field": "Billed Amount",
                            "severity": "ERROR",
                            "message": "Invalid amount.",
                        }
                    ],
                },
            },
            {
                "payment_validation_result": {
                    "status": "REVIEW_REQUIRED",
                    "comparisons": {
                        "billed_amount": {
                            "field_name": "billed_amount",
                            "status": "REVIEW_REQUIRED",
                        }
                    },
                },
            },
        )

        for finding in findings:
            with self.subTest(finding=finding):
                result = find_similar_disputes(
                    _current(
                        dispute=current,
                        historical_disputes=[historical],
                        **finding,
                    )
                )
                self.assertEqual(result.status, "INSUFFICIENT_DATA")
                self.assertIn(
                    "billed_amount",
                    result.analysis_context["unreliable_similarity_attributes"],
                )

    def test_unsupported_codes_are_excluded_with_a_warning(self):
        result = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "reason": "",
                    "claim": {"diagnosisCodes": ["NOT-A-CODE"]},
                },
                historical_disputes=[
                    {
                        "id": "PD-HIST-1",
                        "reason": "",
                        "claim": {"diagnosisCodes": ["NOT-A-CODE"]},
                    }
                ],
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertTrue(
            any("unsupported code format" in warning for warning in result.data_warnings)
        )

    def test_py10_findings_are_reviewer_context_not_similarity_evidence(self):
        communication_result = {
            "communication_status": "REVIEW_REQUIRED",
            "human_review_required": True,
            "contradictions": [{"field": "claim_id", "reason": "Conflicting identifiers."}],
            "unsupported_statements": [{"field": "claim_id"}],
            "grammar_findings": [
                {"kind": "REPEATED_WORD", "text": "review review"}
            ],
            "tone_findings": [
                {"kind": "AGGRESSIVE_OR_ACCUSATORY", "phrase": "you failed to"}
            ],
            "upstream_findings": [
                {"source_agent": "PY-09", "status": "INCOMPLETE"}
            ],
            "tone_assessment": "PROFESSIONALISM_REVIEW_REQUIRED",
            "original_draft": "Claim CLM-UNVERIFIED has been approved.",
            "generated_draft": "Claim CLM-UNVERIFIED has been approved.",
        }
        result = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "provider": "Common Clinic",
                    "reason": "",
                    "claim": {},
                },
                communication_quality_result=communication_result,
                historical_disputes=[
                    {
                        "id": "PD-HIST-1",
                        "provider": "Common Clinic",
                        "reason": "",
                        "claim": {},
                    }
                ],
            )
        )

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        context = result.analysis_context["communication_quality"]
        self.assertTrue(context["human_review_required"])
        self.assertIn(
            {"category": "contradictions", "field": "claim_id"},
            context["findings"],
        )
        self.assertIn(
            {"category": "grammar_findings", "kind": "REPEATED_WORD"},
            context["findings"],
        )
        self.assertIn(
            {
                "category": "tone_findings",
                "kind": "AGGRESSIVE_OR_ACCUSATORY",
                "phrase": "you failed to",
            },
            context["findings"],
        )
        self.assertTrue(
            any(
                finding.get("category") == "upstream_findings"
                and finding.get("source_agent") == "PY-09"
                for finding in context["findings"]
            )
        )
        self.assertEqual(
            context["tone_assessment"],
            "PROFESSIONALISM_REVIEW_REQUIRED",
        )
        self.assertNotIn("original_draft", context)
        self.assertNotIn("generated_draft", context)
        self.assertEqual(communication_result["generated_draft"], "Claim CLM-UNVERIFIED has been approved.")

    def test_empty_history_and_no_comparable_records_are_insufficient(self):
        empty = find_similar_disputes(_current(historical_disputes=[]))
        unrelated = find_similar_disputes(
            _current(
                dispute={
                    "id": "PD-CURRENT",
                    "reason": "",
                    "claim": {},
                },
                historical_disputes=[
                    {"id": "PD-HIST-1", "reason": "", "claim": {}}
                ],
            )
        )

        self.assertEqual(empty.status, "INSUFFICIENT_DATA")
        self.assertEqual(empty.similar_disputes, [])
        self.assertEqual(unrelated.status, "INSUFFICIENT_DATA")
        self.assertEqual(unrelated.similarity_scores, [])

    def test_current_dispute_is_excluded_and_member_data_is_not_a_similarity_feature(self):
        payload = _current(
            dispute={
                **_current()["dispute"],
                "member": "Same Member",
                "reason": "",
                "claim": {},
                "claimId": None,
                "claimType": None,
                "provider": None,
                "pos": None,
                "billedAmount": None,
                "allowedAmount": None,
                "paidAmount": None,
            },
            historical_disputes=[
                {
                    "id": "PD-CURRENT",
                    "claim_id": None,
                    "provider": None,
                    "claim_type": None,
                    "reason": "",
                    "claim": {},
                },
                {
                    "id": "PD-HIST-1",
                    "member": "Same Member",
                    "claim_id": None,
                    "provider": None,
                    "claim_type": None,
                    "reason": "",
                    "claim": {},
                },
            ],
        )

        result = find_similar_disputes(payload)

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertEqual(result.similar_disputes, [])

    def test_input_validation_and_tenant_scoped_repository_use(self):
        with self.assertRaises(ValidationError):
            SimilarDisputeInput.model_validate({"dispute": []})

        agent = SimilarDisputeAgent()
        with (
            patch(
                "backend.app.modules.payer_preidr.agents.similar_dispute_agent.dispute_repository.find_historical_disputes",
                return_value=[],
            ) as find_history,
        ):
            result = agent.analyze(_current(), ORGANIZATION_ID)

        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        find_history.assert_called_once_with(
            dispute_id="PD-CURRENT",
            organization_id=ORGANIZATION_ID,
        )

    def test_agent_requires_a_persisted_dispute_id(self):
        with patch(
            "backend.app.modules.payer_preidr.agents.similar_dispute_agent.dispute_repository.find_historical_disputes"
        ) as find_history:
            with self.assertRaises(ValueError):
                SimilarDisputeAgent().analyze(
                    _current(dispute={"reason": "missing identifier"}),
                    ORGANIZATION_ID,
                )
        find_history.assert_not_called()

    def test_similarity_configuration_is_explicit_and_explainable(self):
        payload = _current(
            historical_disputes=[_candidate()],
            similarity_config={
                "minimum_score": 0.99,
                "feature_weights": {"provider": 0.0},
            },
        )

        result = find_similar_disputes(payload)

        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertEqual(
            result.analysis_context["similarity_configuration"]["source"],
            "CONFIGURED",
        )
        self.assertEqual(
            result.analysis_context["similarity_configuration"]["minimum_score"],
            0.99,
        )
        self.assertEqual(
            result.analysis_context["similarity_configuration"]["feature_weights"][
                "provider"
            ],
            0.0,
        )

    def test_similarity_configuration_rejects_invalid_weights_and_thresholds(self):
        for raw in (
            "{not-json",
            '{"minimum_score":1.1}',
            '{"feature_weights":{"provider":-1}}',
            '{"feature_weights":{"unknown_feature":1}}',
            '{"feature_weights":{"provider":0,"claim_type":0,"service_date":0,"place_of_service":0,"billed_amount":0,"allowed_amount":0,"paid_amount":0,"adjustments":0,"diagnosis_codes":0,"procedure_codes":0,"reason_text":0}}',
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    load_similarity_config(raw)


if __name__ == "__main__":
    unittest.main()
