from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from backend.app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from backend.app.modules.payer_preidr.agents.py13_dispute_triage.schemas import Dimension, PriorityLevel
from backend.app.modules.payer_preidr.schemas.upstream_contracts import EligibilityAssessmentResponse
from backend.app.modules.payer_preidr.schemas.upstream_contracts import DeadlineAssessmentResponse
from backend.app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentResponse
from backend.app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialAssessmentResponse
from backend.app.modules.payer_preidr.schemas.upstream_contracts import QPAValidationOutput


def base(**overrides):
    value = {"dispute_id": "D-1", "assessment_timestamp": "2026-11-11T12:00:00+00:00"}
    value.update(overrides)
    return value


def policy(**overrides):
    scores = {}
    for dimension in Dimension:
        scores[dimension.value] = {"unknown": 20, "known_unclassified": 20, "conflict": 70}
    scores.update({
        Dimension.DEADLINE_URGENCY.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70,
            "overdue": 90, "due": 80, "approaching": 60, "on_track": 5, "risk_flag": 70},
        Dimension.FINANCIAL_EXPOSURE.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70,
            "high": 90, "medium": 60, "low": 10},
        Dimension.ELIGIBILITY_PATHWAY.value: {"unknown": 35, "known_unclassified": 20, "conflict": 70,
            "pass": 5, "fail": 65},
        Dimension.QPA_VALIDATION.value: {"unknown": 30, "known_unclassified": 20, "conflict": 75,
            "pass": 5, "fail": 65},
        Dimension.EVIDENCE_COMPLETENESS.value: {"unknown": 30, "known_unclassified": 20, "conflict": 75,
            "incomplete": 80, "complete": 5},
        Dimension.BATCHING_ISSUES.value: {"unknown": 25, "known_unclassified": 20, "conflict": 75,
            "duplicate": 80, "review": 45, "clear": 5},
        Dimension.OPERATIONAL_RISK.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70,
            "escalation_indicated": 80, "manual_review": 50, "pending_tasks": 40, "workflow_active": 10},
        Dimension.DISPUTE_AGE.value: {"unknown": 20, "known_unclassified": 20, "conflict": 70,
            "high": 80, "medium": 55, "low": 10},
        Dimension.DATA_UNCERTAINTY.value: {"unknown": 20, "known_unclassified": 20, "conflict": 80, "clear": 5},
    })
    rule = {
        "rule_id": "test-policy", "rule_version": "fixture-v1", "name": "test policy",
        "approval_status": "approved", "enabled": True, "fixture_only": True,
        "source_reference": "test-fixture://policy", "effective_from": "2020-01-01",
        "weights": {d.value: "1" for d in Dimension}, "category_scores": scores,
        "priority_thresholds": {"CRITICAL": 95, "HIGH": 70, "MEDIUM": 40, "LOW": 0},
        "financial_currency": "USD",
        "financial_amount_basis": "remaining_disputed_amount",
        "financial_medium_threshold": "5000", "financial_high_threshold": "10000",
        "age_medium_days": 30, "age_high_days": 60,
    }
    rule.update(overrides)
    return {"ruleset_version": "fixture-ruleset", "allow_test_fixtures": True, "rules": [rule]}


def py08(status="OVERDUE"):
    return {"dispute_id": "D-1", "assessment_id": str(uuid4()), "correlation_id": "c8",
        "overall_assessment_status": "RISK", "deadline_results": [
            {"status": status, "calculation_explanation": "From supplied test fixture."}],
        "human_review_required": True, "assessment_timestamp": "2026-11-11T12:00:00+00:00",
        "ruleset_version": "test", "software_version": "test"}


def py07(status="UNKNOWN"):
    return {"dispute_id": "D-1", "assessment_id": str(uuid4()), "correlation_id": "c7",
        "assessment_status": status, "potential_federal_idr_eligibility": None,
        "human_review_required": True, "ruleset_version": "test"}


def py05(status="unknown"):
    return {"status": status, "claim_number": "CL-1", "human_review_required": True}


def py11():
    return {"dispute_id": "D-1", "assessment_id": str(uuid4()), "correlation_id": "c11",
        "overall_status": "UNKNOWN", "human_review_required": True,
        "ruleset_version": "test", "software_version": "test",
        "assessment_timestamp": "2026-11-11T12:00:00+00:00"}


def py12():
    return {"dispute_id": "D-1", "assessment_id": str(uuid4()), "correlation_id": "c12",
        "assessment_timestamp": "2026-11-11T12:00:00+00:00", "status": "UNKNOWN", "currency": "USD",
        "current_payment_total": "100", "baseline_exposure": "1000", "remaining_disputed_amount": "12000",
        "scenarios": [], "calculations": [], "missing_information": [], "warnings": [],
        "human_review_required": True, "human_review_reasons": [], "prediction_status": "UNAVAILABLE",
        "limitations": []}


def test_empty_production_rule_registry_does_not_emit_score_or_priority():
    result = run_py13(base())
    assert result.priority is None
    assert result.overall_score is None
    assert result.priority_status == "UNCONFIGURED"
    assert result.human_review_required
    assert "approved_triage_rule_unavailable" in result.human_review_reasons


def test_fixture_policy_scores_all_nine_dimensions_and_classifies():
    payload = base(py08_deadline_context=py08("OVERDUE"), py12_financial_context=py12(),
        py07_eligibility_context=py07(), py05_qpa_context=py05(), py11_batching_context=py11(),
        evidence={"required_count": 4, "available_count": 1, "missing_references": ["e2", "e3"]},
        operational={"pending_tasks": ["review"]}, data_conflicts=["PY-07/PY-08 mismatch"])
    result = run_py13(payload, policy())
    assert result.priority_status == "CONFIGURED"
    assert result.priority == PriorityLevel.MEDIUM
    assert len(result.dimensions) == 9
    assert result.selected_rule_id == "test-policy"
    assert result.dimensions[0].source_references[0].startswith("PY-08:")
    assert result.is_legal_determination is False
    assert result.is_financial_decision is False


def test_escalation_and_priority_are_separate():
    policy_data = policy(escalation_categories={"deadline_urgency": ["overdue"]})
    result = run_py13(base(py08_deadline_context=py08("OVERDUE")), policy_data)
    assert result.escalation_required
    assert result.priority is not None
    assert "PY-08 confirmed overdue status requires urgent human routing" in result.escalation_reasons
    assert "deadline_urgency:overdue" in result.escalation_reasons
    no_escalation = run_py13(base(), policy())
    assert not no_escalation.escalation_required
    assert no_escalation.human_review_required is True
    high_policy = policy()
    for table in high_policy["rules"][0]["category_scores"].values():
        for category in table:
            table[category] = 75
    high_without_escalation = run_py13(base(), high_policy)
    assert high_without_escalation.priority == PriorityLevel.HIGH
    assert not high_without_escalation.escalation_required
    assert high_without_escalation.human_review_required


def test_confirmed_overdue_escalates_without_a_scoring_policy():
    result = run_py13(base(py08_deadline_context=py08("OVERDUE")))
    assert result.priority is None
    assert result.escalation_required
    assert result.escalation_reasons == ["PY-08 confirmed overdue status requires urgent human routing"]


def test_py08_compliance_flags_are_considered_without_recalculating_deadline():
    deadline = py08("ON_TRACK")
    deadline["compliance_risk_flags"] = ["conflicting_event_data"]
    result = run_py13(base(py08_deadline_context=deadline), policy())
    item = next(x for x in result.dimensions if x.dimension == Dimension.DEADLINE_URGENCY)
    assert item.category == "risk_flag"
    assert "PY-08:compliance_risk:conflicting_event_data" in item.source_references


def test_unknown_eligibility_remains_unknown_not_fail():
    result = run_py13(base(py07_eligibility_context=py07("UNKNOWN")), policy())
    eligibility = next(x for x in result.dimensions if x.dimension == Dimension.ELIGIBILITY_PATHWAY)
    assert eligibility.category == "unknown"
    assert eligibility.score == 35
    assert any(a.action_code == "human_eligibility_review" for a in result.recommended_actions)


def test_exact_upstream_contracts_are_accepted_and_drive_their_dimensions():
    result = run_py13(base(claim_number="CL-1", py12_financial_context=py12(), py08_deadline_context=py08(),
        py07_eligibility_context=py07(), py05_qpa_context=py05(), py11_batching_context=py11()), policy())
    assert result.priority_status == "CONFIGURED"
    assert next(x for x in result.dimensions if x.dimension == Dimension.FINANCIAL_EXPOSURE).category == "high"
    assert next(x for x in result.dimensions if x.dimension == Dimension.DEADLINE_URGENCY).category == "overdue"


def test_bad_upstream_contract_returns_validation_fallback():
    result = run_py13(base(py07_eligibility_context={"assessment_status": "PASS"}), policy())
    assert result.priority_status == "UNKNOWN"
    assert result.validation_errors
    assert result.human_review_required


def test_explicit_cross_source_conflict_only_scores_uncertainty_dimension():
    result = run_py13(base(data_conflicts=["different dispute identity"]), policy())
    data_quality = next(x for x in result.dimensions if x.dimension == Dimension.DATA_UNCERTAINTY)
    deadline = next(x for x in result.dimensions if x.dimension == Dimension.DEADLINE_URGENCY)
    assert data_quality.category == "conflict"
    assert deadline.category == "unknown"
    assert "cross_source_data_conflict" in result.human_review_reasons
    assert any(a.action_code == "reconcile_conflicting_data" for a in result.recommended_actions)


def test_financial_threshold_currency_mismatch_is_not_classified():
    financial = py12()
    financial["currency"] = "EUR"
    result = run_py13(base(py12_financial_context=financial), policy())
    item = next(x for x in result.dimensions if x.dimension == Dimension.FINANCIAL_EXPOSURE)
    assert item.category == "currency_mismatch"
    assert item.score is None
    assert item.missing_information


def test_unverified_evidence_is_not_called_complete():
    result = run_py13(base(evidence={"required_count": 2, "available_count": 2,
                                    "verification_status": "unverified"}), policy())
    evidence = next(x for x in result.dimensions if x.dimension == Dimension.EVIDENCE_COMPLETENESS)
    assert evidence.category == "unverified"
    assert "evidence_verification_status" in evidence.missing_information


def test_fixture_rule_isolation_and_inactive_rules():
    config = policy()
    config["allow_test_fixtures"] = False
    result = run_py13(base(), config)
    assert result.priority_status == "UNCONFIGURED"
    assert "unapproved_disabled_or_out_of_effective_date_rules_ignored" in result.human_review_reasons
    config = policy(enabled=False)
    assert run_py13(base(), config).priority is None


def test_threshold_and_weight_validation():
    config = policy()
    config["rules"][0]["priority_thresholds"].pop("LOW")
    result = run_py13(base(), config)
    assert result.validation_errors
    assert result.priority_status == "UNKNOWN"


def test_evidence_count_conflict_and_date_validation():
    invalid_count = run_py13(base(evidence={"required_count": 1, "available_count": 2}))
    assert invalid_count.validation_errors
    invalid_timestamp = run_py13(base(assessment_timestamp="2026-11-11T12:00:00"))
    assert invalid_timestamp.validation_errors


def test_assessment_response_is_repeatable_and_actions_are_non_authoritative():
    first, second = run_py13(base(), policy()), run_py13(base(), policy())
    assert first.overall_score == second.overall_score
    assert first.recommended_actions[0].action_code == second.recommended_actions[0].action_code
    assert first.is_settlement_authorization is False
    assert all("authorized" not in action.description.lower() for action in first.recommended_actions)
