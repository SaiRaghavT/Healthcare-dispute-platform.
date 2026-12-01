from copy import deepcopy
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py07_eligibility_pathway import (
    AssessmentStatus,
    EligibilityAssessmentRequest,
    FactAvailability,
    PY07Config,
    RuleApprovalStatus,
    RuleDefinition,
    run_py07,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.rules import PRODUCTION_RULES, default_config


def request(**overrides):
    payload = {
        "dispute_id": "DISP-1",
        "assessment_id": "00000000-0000-0000-0000-000000000007",
        "correlation_id": "corr-7",
        "context": {
            "service": {
                "service_type": {
                    "value": "fixture-service",
                    "availability": "available",
                    "source": "fixture",
                    "evidence_refs": ["ev-1"],
                }
            }
        },
    }
    payload.update(overrides)
    return payload


def rule(*, expected="fixture-service", rule_id="TEST-ONLY-1", enabled=True,
         approval_status="approved", fixture_only=True, required_facts=None,
         fact_path="service.service_type", human_review_required=False):
    return {
        "rule_id": rule_id,
        "name": "Artificial test fixture",
        "description": "Artificial test-only condition; not a legal criterion.",
        "enabled": enabled,
        "approval_status": approval_status,
        "rule_version": "fixture-v1",
        "source_reference": "test-fixture://not-a-legal-source",
        "required_facts": required_facts or [],
        "evaluation": {
            "conditions": [{"fact_path": fact_path, "operator": "eq", "expected_value": expected}],
            "human_review_required": human_review_required,
        },
        "fixture_only": fixture_only,
    }


def config(*rules, allow_test_fixtures=True):
    return {
        "ruleset_version": "test-ruleset-v1",
        "rules": list(rules),
        "allow_test_fixtures": allow_test_fixtures,
    }


def decision_fields(response):
    data = response.model_dump(mode="json")
    data.pop("assessment_timestamp")
    return data


def test_valid_input_with_empty_production_registry_returns_unknown():
    result = run_py07(request())
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert result.potential_federal_idr_eligibility is None
    assert result.human_review_required is True
    assert result.is_legal_determination is False
    assert result.rule_evaluations == []


def test_artificial_test_only_satisfied_rule_produces_pass():
    result = run_py07(request(), config(rule()))
    assert result.assessment_status == AssessmentStatus.PASS
    assert result.potential_federal_idr_eligibility is True
    assert result.rule_evaluations[0].status == "PASS"
    assert result.rule_evaluations[0].evidence_references == ["ev-1"]


def test_artificial_test_only_unsatisfied_rule_produces_fail():
    result = run_py07(request(), config(rule(expected="other")))
    assert result.assessment_status == AssessmentStatus.FAIL
    assert result.potential_federal_idr_eligibility is False
    assert result.rule_evaluations[0].status == "FAIL"


def test_missing_required_fact_produces_unknown():
    result = run_py07(request(context={}), config(rule()))
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert "service.service_type" in result.missing_information


def test_conflicting_material_fact_produces_conflict():
    result = run_py07(request(context={
        "service": {"service_type": {"availability": "conflict", "reason": "source records disagree"}}
    }), config(rule()))
    assert result.assessment_status == AssessmentStatus.CONFLICT
    assert result.potential_federal_idr_eligibility is None
    assert "service.service_type" in result.conflicting_information


def test_multiple_rules_aggregate_conservatively_and_keep_all_findings():
    result = run_py07(request(), config(rule(rule_id="PASS"), rule(expected="other", rule_id="FAIL")))
    assert result.assessment_status == AssessmentStatus.FAIL
    assert [finding.rule_id for finding in result.findings] == ["PASS", "FAIL"]

    with_unknown = run_py07(request(), config(
        rule(rule_id="PASS"), rule(fact_path="plan.funding_type", rule_id="UNKNOWN")
    ))
    assert with_unknown.assessment_status == AssessmentStatus.UNKNOWN
    assert len(with_unknown.rule_evaluations) == 2


@pytest.mark.parametrize("enabled,approval", [
    (False, RuleApprovalStatus.APPROVED.value),
    (True, RuleApprovalStatus.PENDING_APPROVAL.value),
    (True, RuleApprovalStatus.DRAFT.value),
])
def test_disabled_or_unapproved_rules_are_ignored(enabled, approval):
    result = run_py07(request(), config(rule(enabled=enabled, approval_status=approval)))
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert result.rule_evaluations == []
    assert "unapproved_or_disabled_rules_ignored" in result.review_reason_codes


def test_test_fixture_is_not_enabled_without_explicit_test_gate():
    result = run_py07(request(), config(rule(), allow_test_fixtures=False))
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert result.rule_evaluations == []


def test_qpa_failure_does_not_establish_federal_idr_ineligibility():
    payload = request(qpa_validation_context={"status": "fail", "validation_scope": "data_quality_only"})
    result = run_py07(payload)
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert result.potential_federal_idr_eligibility is None
    assert not any("qpa" in finding.code for finding in result.findings)


def test_missing_evidence_does_not_automatically_establish_ineligibility():
    payload = request(evidence_references=[])
    result = run_py07(payload)
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert result.potential_federal_idr_eligibility is None


def test_human_review_flags_for_unknown_and_configured_review():
    assert run_py07(request()).human_review_required is True
    configured_review = run_py07(request(), config(rule(human_review_required=True)))
    assert configured_review.assessment_status == AssessmentStatus.PASS
    assert configured_review.human_review_required is True
    passed_without_configured_review = run_py07(request(), config(rule()))
    assert passed_without_configured_review.human_review_required is False


def test_repeated_identical_input_and_rules_have_deterministic_decision_payload():
    payload = request()
    rules = config(rule(), rule(expected="other", rule_id="FAIL"))
    first = run_py07(deepcopy(payload), deepcopy(rules))
    second = run_py07(deepcopy(payload), deepcopy(rules))
    assert decision_fields(first) == decision_fields(second)


def test_invalid_requests_return_structured_validation_error_without_echoing_input():
    result = run_py07({"dispute_id": "", "sensitive": "do-not-echo"})
    assert result.assessment_status == AssessmentStatus.UNKNOWN
    assert result.human_review_required is True
    assert result.validation_errors
    assert "do-not-echo" not in str(result.model_dump())


def test_invalid_fact_availability_value_is_rejected_by_schema():
    with pytest.raises(ValidationError):
        EligibilityAssessmentRequest.model_validate({
            "dispute_id": "DISP-1",
            "context": {"service": {"x": {"value": True, "availability": "unknown"}}},
        })


def test_production_registry_is_empty_and_default_config_contains_no_rules():
    assert PRODUCTION_RULES == ()
    assert PY07Config().rules == []
    assert default_config().rules == []


def test_configured_fact_conflict_without_a_rule_still_requires_review():
    result = run_py07(request(context={"conflicts": [
        {"fact_path": "plan.funding_type", "values": ["a", "b"], "explanation": "sources disagree"}
    ]}))
    assert result.assessment_status == AssessmentStatus.CONFLICT
    assert result.human_review_required is True
    assert result.conflicting_information == ["plan.funding_type"]
