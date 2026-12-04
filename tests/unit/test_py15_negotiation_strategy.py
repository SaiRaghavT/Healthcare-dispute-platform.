from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import StrategyClass


def base(**overrides):
    data = {"dispute_id": "D-15", "claim_id": "claim-15", "claim_number": "CL-15",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00"}
    data.update(overrides)
    return data


def py05(status="pass"):
    return {"status": status, "claim_number": "CL-15", "validated_qpa": "75.00" if status == "pass" else None,
            "human_review_required": status != "pass", "rule_version": "qpa-test-v1",
            "evidence_refs": ["qpa-evidence-1"]}


def py07(status="PASS", review=False):
    return {"dispute_id": "D-15", "assessment_id": str(uuid4()), "correlation_id": "c7",
            "assessment_status": status, "potential_federal_idr_eligibility": status == "PASS",
            "human_review_required": review, "ruleset_version": "elig-test-v1"}


def py08(status="ON_TRACK", review=False):
    overall = {"ON_TRACK": "ON_TRACK", "UNKNOWN": "UNKNOWN", "CONFLICT": "CONFLICT"}.get(status, "RISK")
    return {"dispute_id": "D-15", "assessment_id": str(uuid4()), "correlation_id": "c8",
            "overall_assessment_status": overall, "deadline_results": [
                {"status": status, "calculation_explanation": "test upstream result"}],
            "human_review_required": review, "assessment_timestamp": "2026-11-11T12:00:00+00:00",
            "ruleset_version": "deadline-test-v1", "software_version": "test"}


def py11(status="PASS", review=False):
    return {"dispute_id": "D-15", "assessment_id": str(uuid4()), "correlation_id": "c11",
            "overall_status": status, "human_review_required": review,
            "ruleset_version": "batch-test-v1", "software_version": "test",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00"}


def py12(status="PASS", currency="USD", **changes):
    data = {"dispute_id": "D-15", "assessment_id": str(uuid4()), "correlation_id": "c12",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00", "status": status, "currency": currency,
            "current_payment_total": "25.00", "baseline_exposure": "100.555", "remaining_disputed_amount": "100.555",
            "scenarios": [], "calculations": [], "missing_information": [], "warnings": [],
            "human_review_required": status != "PASS", "human_review_reasons": [], "prediction_status": "UNAVAILABLE",
            "limitations": []}
    data.update(changes)
    return data


def py12_scenarios():
    return [
        {"scenario_id": "settle-a", "scenario_type": "settlement", "status": "PASS", "gross_payment": "40",
         "costs": "5", "total_exposure": "45", "delta_vs_baseline": "20", "currency": "USD"},
        {"scenario_id": "idr-a", "scenario_type": "idr", "status": "PASS", "gross_payment": "60",
         "costs": "10", "total_exposure": "70", "delta_vs_baseline": "45", "currency": "USD"},
        {"scenario_id": "correct-a", "scenario_type": "correct_reprocess", "status": "PASS", "gross_payment": "30",
         "costs": "3", "total_exposure": "33", "delta_vs_baseline": "8", "currency": "USD"},
        {"scenario_id": "close-a", "scenario_type": "withdraw_close", "status": "PASS", "gross_payment": "0",
         "costs": "2", "total_exposure": "2", "delta_vs_baseline": "-23", "currency": "USD"},
    ]


def py13(priority="MEDIUM", escalation=False, review=False):
    return {"dispute_id": "D-15", "assessment_id": str(uuid4()), "correlation_id": "c13",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00", "priority": priority,
            "priority_status": "CONFIGURED", "overall_score": "55.00", "dimensions": [],
            "escalation_required": escalation, "escalation_reasons": ["fixture escalation"] if escalation else [],
            "human_review_required": review, "human_review_reasons": [], "recommended_actions": [],
            "selected_rule_id": "triage-v1", "selected_rule_version": "1",
            "ruleset_version": "triage-test-v1", "software_version": "test",
            "missing_information": [], "warnings": []}


def strategy_rule(**overrides):
    rule = {"rule_id": "neg-rule", "name": "test negotiation rule", "rule_version": "fixture-1",
            "strategy": "NEGOTIATE", "enabled": True, "approval_status": "approved", "fixture_only": True,
            "source_reference": "test-fixture://negotiation", "rationale": "Configured test rule matched.",
            "next_action": "Refer for human negotiation review.", "precedence": 10,
            "required_contexts": ["PY-07", "PY-08", "PY-12"],
            "conditions": [{"field": "py07_status", "any_of": ["PASS"]},
                           {"field": "py08_overall_status", "any_of": ["ON_TRACK"]},
                           {"field": "py12_status", "any_of": ["PASS"]}]}
    rule.update(overrides)
    return rule


def financial_authority(**overrides):
    data = {"authority_id": "AUTH-1", "authority_reference": "finance-policy-test-v1",
            "approval_status": "approved", "approved_by": "approver-test",
            "approved_at": "2026-01-01T00:00:00+00:00", "effective_from": "2026-01-01",
            "maximum_offer_amount": "75.555", "maximum_concession_amount": "40", "currency": "USD"}
    data.update(overrides)
    return data


def offer_rule(**overrides):
    rule = {"rule_id": "offer-rule", "name": "test offer range", "rule_version": "offer-fixture-1",
            "enabled": True, "approval_status": "approved", "fixture_only": True,
            "source_reference": "test-fixture://offer-range", "minimum_offer": "1.235",
            "maximum_offer": "90.999", "currency": "USD", "exposure_basis": "remaining_disputed_amount",
            "required_eligibility_statuses": ["PASS"], "required_deadline_statuses": ["ON_TRACK"],
            "counteroffer_policy": {"allow_another_counteroffer_when_within_limits": True,
                                    "escalate_when_outside_limits": True},
            "rounding_places": 2, "financial_authority": financial_authority()}
    rule.update(overrides)
    return rule


def config(*, strategy=True, offer=False, **overrides):
    data = {"ruleset_version": "fixture-set-v1", "allow_test_fixtures": True,
            "negotiation_rules": [strategy_rule()] if strategy else [],
            "offer_range_rules": [offer_rule()] if offer else []}
    data.update(overrides)
    return data


def concession_rule(**overrides):
    rule = {"rule_id": "concession-rule", "name": "test concession policy", "rule_version": "concession-fixture-v1",
            "enabled": True, "approval_status": "approved", "fixture_only": True,
            "source_reference": "test-fixture://concession", "maximum_concession_amount": "30",
            "recommended_concession_amount": "10", "currency": "USD",
            "exposure_basis": "remaining_disputed_amount", "financial_authority": financial_authority()}
    rule.update(overrides)
    return rule


def counteroffer(amount="60", previous="50", currency="USD", **overrides):
    data = {"provider_counteroffer": amount, "previous_payer_offer": previous, "currency": currency,
            "round_id": "round-2", "round_number": 2, "timestamp": "2026-11-11T11:00:00+00:00",
            "source_actor": "provider-representative", "supporting_references": ["provider-counter-2"],
            "financial_authority_reference": "finance-policy-test-v1"}
    data.update(overrides)
    return data


def negotiation_event(event_id, round_id, round_number, event_type, amount, timestamp, **overrides):
    data = {"event_id": event_id, "round_id": round_id, "round_number": round_number,
            "event_type": event_type, "amount": amount, "currency": "USD", "timestamp": timestamp,
            "source_actor": "payer-analyst", "decision_status": "PROPOSED", "rationale": "test event",
            "supporting_references": [f"ref-{event_id}"]}
    data.update(overrides)
    return data


def full_context(**overrides):
    data = {"py05_qpa_context": py05(), "py07_eligibility_context": py07(),
            "py08_deadline_context": py08(), "py11_batching_context": py11(),
            "py12_financial_context": py12(), "py13_triage_context": py13()}
    data.update(overrides)
    return data


def test_valid_minimal_request_has_no_default_strategy_or_authority():
    result = run_py15(base())
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert result.recommendation_status == "NO_RECOMMENDATION"
    assert result.should_consider_negotiating is None
    assert result.offer_range.status == "NOT_CONFIGURED"
    assert result.human_review_required


def test_complete_upstream_context_satisfies_configured_strategy():
    result = run_py15(base(**full_context()), config())
    assert result.strategy == StrategyClass.NEGOTIATE
    assert result.strategy_rule_id == "neg-rule"
    assert result.strategy_rule_source_reference == "test-fixture://negotiation"
    assert result.should_consider_negotiating is True
    assert result.recommendation_status == "REVIEW_REQUIRED"
    assert all(item.source_agent in {"PY-07", "PY-08", "PY-12"} for item in result.factors)


def test_configured_financial_condition_influences_strategy_and_is_traceable():
    rule = strategy_rule(financial_conditions=[{"exposure_basis": "remaining_disputed_amount",
        "currency": "USD", "minimum_amount": "100"}])
    result = run_py15(base(**full_context()), config(negotiation_rules=[rule]))
    assert result.strategy == StrategyClass.NEGOTIATE
    assert any(item.factor == "financial_condition:remaining_disputed_amount" and item.source_agent == "PY-12"
               for item in result.factors)
    rule["financial_conditions"][0]["minimum_amount"] = "101"
    result = run_py15(base(**full_context()), config(negotiation_rules=[rule]))
    assert result.strategy == StrategyClass.NO_RECOMMENDATION


def test_missing_optional_upstream_outputs_are_reported_without_failure():
    result = run_py15(base(), config())
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert "required_strategy_inputs_missing" in result.human_review_reasons
    assert any(item.startswith("required_upstream_context:") for item in result.missing_information)


@pytest.mark.parametrize("field", ["py05_qpa_context", "py07_eligibility_context", "py08_deadline_context",
                                    "py11_batching_context", "py12_financial_context", "py13_triage_context"])
def test_invalid_upstream_contracts_are_rejected(field):
    result = run_py15(base(**{field: {}}), config())
    assert result.recommendation_status == "VALIDATION_ERROR"
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert result.validation_errors
    assert result.execution_authorized is False


def test_unknown_and_conflicting_eligibility_are_not_treated_as_failure():
    for status in ("UNKNOWN", "CONFLICT"):
        result = run_py15(base(**full_context(py07_eligibility_context=py07(status))), config())
        assert result.strategy == StrategyClass.NO_RECOMMENDATION
        assert any(f"PY-07 status is {status}" in reason for reason in result.human_review_reasons)


def test_missing_financial_exposure_prevents_offer_range():
    financial = py12(remaining_disputed_amount=None, baseline_exposure=None)
    result = run_py15(base(**full_context(py12_financial_context=financial)), config(offer=True))
    assert result.strategy == StrategyClass.NEGOTIATE
    assert result.offer_range.status == "UNAVAILABLE"
    assert "py12_financial_context.remaining_disputed_amount" in result.offer_range.missing_information


def test_currency_mismatch_prevents_offer_range():
    result = run_py15(base(**full_context(py12_financial_context=py12(currency="EUR"))), config(offer=True))
    assert result.offer_range.status == "UNAVAILABLE"
    assert "currency_consistency" in result.offer_range.missing_information


def test_no_approved_policy_inactive_policy_and_expired_policy_do_not_recommend():
    assert run_py15(base(**full_context())).strategy == StrategyClass.NO_RECOMMENDATION
    inactive = strategy_rule(enabled=False)
    expired = strategy_rule(effective_to="2026-01-01")
    for rule in (inactive, expired):
        result = run_py15(base(**full_context()), config(negotiation_rules=[rule]))
        assert result.strategy == StrategyClass.NO_RECOMMENDATION
        assert "inactive_unapproved_fixture_or_expired_rules_ignored" in result.human_review_reasons


def test_fixture_policy_requires_explicit_test_opt_in():
    fixture_config = config()
    fixture_config["allow_test_fixtures"] = False
    result = run_py15(base(**full_context()), fixture_config)
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert result.strategy_rule_id is None


def test_missing_financial_authority_is_explicitly_unavailable():
    result = run_py15(base(**full_context()), config(offer=True, offer_range_rules=[offer_rule(financial_authority=None)]))
    assert result.offer_range.status == "UNAVAILABLE"
    assert "approved_financial_authority" in result.offer_range.missing_information


def test_strategy_authority_reference_must_match_offer_authority():
    rule = strategy_rule(financial_authority_reference="required-authority")
    result = run_py15(base(**full_context()), config(offer=True, negotiation_rules=[rule]))
    assert result.offer_range.status == "UNAVAILABLE"
    assert "strategy_rule_financial_authority_reference_match" in result.offer_range.missing_information


def test_configured_strategy_and_offer_range_are_separate_from_approval():
    result = run_py15(base(**full_context()), config(offer=True))
    assert result.strategy == StrategyClass.NEGOTIATE
    assert result.offer_range.status == "AVAILABLE"
    assert result.offer_range.minimum == Decimal("1.24")
    assert result.offer_range.maximum == Decimal("75.55")
    assert result.offer_range.authorized_maximum_amount == Decimal("75.555")
    assert result.offer_range.py12_exposure_amount == Decimal("100.555")
    assert result.offer_range.approval_status == "NOT_APPROVED"
    assert result.offer_range.source_reference == "test-fixture://offer-range"
    assert result.human_review_required
    assert "offer_requires_human_authorization" in result.human_review_reasons


def test_invalid_range_configuration_does_not_produce_recommendation():
    result = run_py15(base(**full_context()), config(offer=True,
        offer_range_rules=[offer_rule(minimum_offer="100", maximum_offer="50")]))
    assert result.validation_errors
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert result.execution_authorized is False


def test_offer_rule_cannot_use_nonmatching_eligibility_or_deadline():
    result = run_py15(base(**full_context(py07_eligibility_context=py07("FAIL"))), config(offer=True))
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    config_data = config(offer=True)
    config_data["negotiation_rules"][0]["conditions"] = [
        condition for condition in config_data["negotiation_rules"][0]["conditions"]
        if condition["field"] != "py08_overall_status"]
    result = run_py15(base(**full_context(py08_deadline_context=py08("APPROACHING"))), config_data)
    assert result.strategy == StrategyClass.NEGOTIATE
    assert result.offer_range.status == "UNAVAILABLE"
    assert "permitted_py08_deadline_statuses" in result.offer_range.missing_information


def test_prediction_is_unavailable_unless_passed_through_from_py12():
    result = run_py15(base(**full_context()), config())
    assert result.prediction_status == "UNAVAILABLE"
    prediction = {"provenance": "approved-prediction-service", "model_version": "model-v7",
                  "approved": True, "eligible": True, "win_probability": "0.65",
                  "award_low": "50", "award_high": "90", "confidence_interval": {"level": "90%"},
                  "top_factors": ["factor-a"], "similar_cases": ["case-1"], "limitations": ["limited data"]}
    financial = py12(prediction=prediction, prediction_status="EXTERNALLY_SUPPLIED_REQUIRES_REVIEW")
    result = run_py15(base(**full_context(py12_financial_context=financial)), config())
    assert result.prediction_status == "AVAILABLE_FROM_PY12"
    assert result.prediction.model_version == "model-v7"
    assert result.prediction.confidence_interval == {"level": "90%"}
    assert "externally_supplied_prediction_requires_human_review" in result.human_review_reasons
    unapproved = {**prediction, "approved": False}
    result = run_py15(base(**full_context(py12_financial_context=py12(
        prediction=unapproved, prediction_status="EXTERNALLY_SUPPLIED_REQUIRES_REVIEW"))), config())
    assert result.prediction_status == "INVALID_UPSTREAM"
    assert result.prediction is None


def test_triage_escalation_is_preserved():
    result = run_py15(base(**full_context(py13_triage_context=py13(escalation=True))), config())
    assert result.escalation_required
    assert "fixture escalation" in result.escalation_reasons


def test_financial_context_and_rule_provenance_are_preserved():
    result = run_py15(base(**full_context()), config())
    assert result.financial_context.remaining_disputed_amount == Decimal("100.555")
    assert result.py05_qpa_context.evidence_refs == ["qpa-evidence-1"]
    assert result.py13_triage_context.selected_rule_id == "triage-v1"
    assert result.strategy_rule_version == "fixture-1"
    assert result.factors[0].source_agent == "PY-07"
    assert "Configured test rule matched." in result.rationale


def test_human_review_and_no_automatic_authorization():
    result = run_py15(base(**full_context(py05_qpa_context=py05("unknown"),
        py07_eligibility_context=py07("UNKNOWN", review=True))), config())
    assert result.human_review_required
    assert any("PY-05" in reason for reason in result.human_review_reasons)
    assert result.approval_status == "NOT_APPROVED"
    assert result.execution_authorized is False
    assert result.is_settlement_approved is False
    assert result.is_offer_submitted is False
    assert result.is_idr_submitted is False
    assert result.payment_authorized is False


def test_invalid_payload_langgraph_repeatability_and_safe_error():
    invalid = run_py15({})
    assert invalid.recommendation_status == "VALIDATION_ERROR"
    assert invalid.validation_errors
    payload = base(**full_context())
    first, second = run_py15(payload, config()), run_py15(payload, config())
    assert first.strategy == second.strategy
    assert first.rationale == second.rationale
    assert first.execution_authorized is False


def test_matching_rules_use_precedence_and_ties_return_no_recommendation():
    low = strategy_rule(rule_id="low", precedence=1, strategy="GATHER_EVIDENCE")
    high = strategy_rule(rule_id="high", precedence=2, strategy="CORRECT_AND_REASSESS")
    result = run_py15(base(**full_context()), config(negotiation_rules=[low, high]))
    assert result.strategy == StrategyClass.CORRECT_AND_REASSESS
    tie = strategy_rule(rule_id="tie", precedence=2, strategy="EARLY_SETTLEMENT")
    result = run_py15(base(**full_context()), config(negotiation_rules=[high, tie]))
    assert result.strategy == StrategyClass.NO_RECOMMENDATION
    assert "negotiation_rule_precedence_conflict" in result.human_review_reasons


@pytest.mark.parametrize(("amount", "within", "escalate"), [("1", False, True), ("50", True, False), ("80", False, True)])
def test_counteroffers_below_within_and_above_configured_limits(amount, within, escalate):
    result = run_py15(base(**full_context(counteroffer=counteroffer(amount=amount))), config(offer=True))
    evaluation = result.counteroffer_evaluation
    assert evaluation.status == "EVALUATED"
    assert evaluation.within_configured_limits is within
    assert evaluation.escalation_required is escalate
    if within:
        assert evaluation.may_consider_another_counteroffer is True
    assert evaluation.human_review_required
    assert result.is_offer_submitted is False


def test_counteroffer_difference_round_and_source_are_traceable():
    result = run_py15(base(**full_context(counteroffer=counteroffer(amount="65", previous="50"))), config(offer=True))
    evaluation = result.counteroffer_evaluation
    assert evaluation.difference_provider_minus_payer == Decimal("15")
    assert evaluation.round_id == "round-2"
    assert evaluation.round_number == 2
    assert evaluation.source_actor == "provider-representative"
    assert evaluation.supporting_references == ["provider-counter-2"]


def test_counteroffer_currency_mismatch_is_not_compared_to_limits():
    result = run_py15(base(**full_context(counteroffer=counteroffer(currency="EUR"))), config(offer=True))
    evaluation = result.counteroffer_evaluation
    assert evaluation.difference_provider_minus_payer == Decimal("10")
    assert evaluation.within_configured_limits is None
    assert "counteroffer_currency_does_not_match_py12" in evaluation.missing_information
    assert evaluation.human_review_required


def test_counteroffer_without_previous_offer_reports_missing_difference_input():
    result = run_py15(base(**full_context(counteroffer=counteroffer(previous=None))), config(offer=True))
    evaluation = result.counteroffer_evaluation
    assert evaluation.status == "EVALUATED"
    assert evaluation.difference_provider_minus_payer is None
    assert "previous_payer_offer" in evaluation.missing_information


def test_counteroffer_with_unavailable_financial_exposure_cannot_be_evaluated():
    financial = py12(remaining_disputed_amount=None, baseline_exposure=None)
    result = run_py15(base(**full_context(py12_financial_context=financial,
        counteroffer=counteroffer())), config(offer=True))
    assert result.counteroffer_evaluation.status == "UNAVAILABLE"
    assert result.counteroffer_evaluation.within_configured_limits is None
    assert result.human_review_required


def test_counteroffer_without_authority_and_counteroffer_policy_does_not_recommend_response():
    result = run_py15(base(**full_context(counteroffer=counteroffer())), config(offer=True,
        offer_range_rules=[offer_rule(financial_authority=None)]))
    assert result.counteroffer_evaluation.status == "UNAVAILABLE"
    assert result.counteroffer_evaluation.may_consider_another_counteroffer is None
    assert result.human_review_required


def test_concession_within_policy_is_separate_from_recommendation_and_approval():
    result = run_py15(base(**full_context(proposed_concession={"proposed_amount": "20", "currency": "USD",
        "source_reference": "payer-proposal"})), config(concession_rules=[concession_rule()]))
    assessment = result.concession_assessment
    assert assessment.status == "EVALUATED"
    assert assessment.permitted is True
    assert assessment.within_authority is True
    assert assessment.permitted_limit == Decimal("30")
    assert assessment.authorized_limit == Decimal("40")
    assert assessment.recommended_amount == Decimal("10")
    assert assessment.approved_amount is None
    assert assessment.approval_status == "NOT_APPROVED"
    assert result.human_review_required


def test_concession_above_configured_and_authority_limits_escalates():
    result = run_py15(base(**full_context(proposed_concession={"proposed_amount": "80", "currency": "USD"})),
                      config(concession_rules=[concession_rule()]))
    assessment = result.concession_assessment
    assert assessment.permitted is False
    assert assessment.within_authority is False
    assert assessment.escalation_required
    assert "concession_authority_missing_or_limit_exceeded" in result.escalation_reasons
    assert assessment.approved_amount is None


def test_concession_missing_authority_requires_review_and_escalation():
    result = run_py15(base(**full_context(proposed_concession={"proposed_amount": "20", "currency": "USD"})),
                      config(concession_rules=[concession_rule(financial_authority=None)]))
    assert result.concession_assessment.status == "UNAVAILABLE"
    assert result.concession_assessment.escalation_required
    assert result.concession_assessment.authorized_limit is None
    assert result.human_review_required


def test_offer_authority_does_not_imply_concession_authority():
    authority = financial_authority(maximum_concession_amount=None)
    result = run_py15(base(**full_context(proposed_concession={"proposed_amount": "20", "currency": "USD"})),
                      config(concession_rules=[concession_rule(financial_authority=authority)]))
    assert result.concession_assessment.status == "UNAVAILABLE"
    assert "approved_concession_authority_limit" in result.concession_assessment.missing_information


def test_scenario_comparison_preserves_py12_results_without_estimating_missing_options():
    financial = py12(scenarios=py12_scenarios())
    result = run_py15(base(**full_context(py12_financial_context=financial)), config())
    comparisons = {item.option.value: item for item in result.scenario_comparisons}
    assert comparisons["ACCEPT_PROPOSED_SETTLEMENT"].status == "AVAILABLE"
    assert comparisons["ACCEPT_PROPOSED_SETTLEMENT"].py12_scenarios[0].total_exposure == Decimal("45")
    assert comparisons["PROCEED_TO_NEXT_IDR_STAGE"].py12_scenarios[0].scenario_id == "idr-a"
    assert comparisons["CORRECT_OR_REPROCESS"].status == "AVAILABLE"
    assert comparisons["WITHDRAW_OR_CLOSE"].status == "AVAILABLE"
    assert comparisons["CONTINUE_NEGOTIATION"].status == "UNAVAILABLE"
    assert "separately authorized" in comparisons["PROCEED_TO_NEXT_IDR_STAGE"].operational_consideration


def test_multiple_round_history_is_preserved_and_invalid_history_is_rejected():
    history = [
        negotiation_event("event-1", "round-1", 1, "PAYER_OFFER", "40", "2026-11-10T10:00:00+00:00"),
        negotiation_event("event-2", "round-1", 1, "PROVIDER_COUNTEROFFER", "55", "2026-11-10T11:00:00+00:00",
                          source_actor="provider"),
        negotiation_event("event-3", "round-2", 2, "PAYER_OFFER", "50", "2026-11-11T10:00:00+00:00"),
    ]
    result = run_py15(base(**full_context(negotiation_history=history)), config())
    assert [event.event_id for event in result.negotiation_history] == ["event-1", "event-2", "event-3"]
    duplicate = run_py15(base(**full_context(negotiation_history=[history[0], history[0]])), config())
    assert duplicate.recommendation_status == "VALIDATION_ERROR"
    out_of_order = run_py15(base(**full_context(negotiation_history=[history[1], history[0]])), config())
    assert out_of_order.recommendation_status == "VALIDATION_ERROR"


def test_human_approved_offer_is_echoed_but_not_generated_by_py15():
    approved = {"amount": "50", "currency": "USD", "approved_by": "human-approver",
                "approved_at": "2026-11-11T10:30:00+00:00", "approval_reference": "approval-77"}
    result = run_py15(base(**full_context(human_approved_offer=approved)), config(offer=True))
    assert result.human_approved_offer.approval_reference == "approval-77"
    assert result.initial_offer_recommendation.status == "NOT_CONFIGURED"
    assert result.approval_status == "NOT_APPROVED"
    assert "caller_supplied_human_approval_record_not_independently_verified" in result.human_review_reasons


def test_initial_offer_recommendation_is_configured_but_not_authorized():
    result = run_py15(base(**full_context()), config(offer=True,
        offer_range_rules=[offer_rule(recommended_initial_offer="30")]))
    assert result.initial_offer_recommendation.status == "AVAILABLE"
    assert result.initial_offer_recommendation.recommended_amount == Decimal("30.00")
    assert result.initial_offer_recommendation.approval_status == "NOT_APPROVED"
    assert result.execution_authorized is False


def test_communication_draft_separates_facts_from_suggested_language():
    financial = py12(scenarios=py12_scenarios())
    result = run_py15(base(**full_context(py12_financial_context=financial,
        py07_eligibility_context=py07("UNKNOWN"))), config())
    draft = result.communication_draft
    assert draft.factual_evidence
    assert any(f.source_agent == "PY-12" and "45 USD" in f.factual_statement for f in draft.factual_evidence)
    assert draft.suggested_talking_points
    assert draft.approval_status == "NOT_APPROVED"
    assert draft.send_authorized is False


def test_py15_consumes_py14_similar_dispute_result_via_workflow_adapter():
    from backend.app.modules.payer_preidr.services.upstream_adapter_service import run_py15_for_workflow

    state = {
        "workflow_id": "wf-py14-py15",
        "organization_id": "11111111-1111-1111-1111-111111111111",
        "dispute": {"id": "D-15", "claimId": "CL-15", "provider": "Provider A"},
        "negotiation_config": config(offer=True),
        "eligibility_pathway_result": {
            "agent_id": "PY-07",
            "status": "ELIGIBLE",
            "selected_pathway": "FEDERAL_IDR",
            "federal_idr_eligibility": "ELIGIBLE",
            "review_required": False,
        },
        "deadline_compliance_result": {
            "agent_id": "PY-08",
            "status": "COMPLETED",
            "deadlines": [{"status": "UPCOMING", "explanation": "Test deadline"}],
            "review_required": False,
        },
        "financial_exposure_result": py12("PASS"),
        "similar_dispute_result": {
            "status": "MATCHES_FOUND",
            "similar_disputes": [
                {"id": "HIST-1", "resolution_outcome": "SETTLED", "settlement_amount": "62.50", "similarity_score": 0.91},
                {"id": "HIST-2", "outcome": "SETTLED", "agreed_amount": "70.00", "similarity_score": 0.84},
            ],
            "similarity_scores": [0.91, 0.84],
            "matching_attributes": ["procedure_code", "payer_plan"],
            "pattern_categories": ["QPA_UNDERPAYMENT"],
            "recurring_issues": ["Underpayment vs QPA"],
            "historical_resolution_summary": "Prior matching disputes settled near 62.50-70.00 USD.",
            "similarity_explanation": {"similarity_rationale": "Consistent QPA underpayment pattern."},
            "review_required": False,
        },
    }
    res = run_py15_for_workflow(state)
    assert res["strategy"] == "NEGOTIATE"
    assert res["py14_similar_dispute_context"]["status"] == "MATCHES_FOUND"
    assert res["py14_similar_dispute_context"]["match_count"] == 2
    assert res["py14_similar_dispute_context"]["historical_outcomes"] == ["SETTLED"]
    assert any(f["source_agent"] == "PY-14" and "SETTLED" in f["observed_value"] for f in res["factors"])
    assert any("Consistent QPA underpayment pattern." in r for r in res["rationale"])
    assert any(f["source_agent"] == "PY-14" for f in res["communication_draft"]["factual_evidence"])
    assert res["approval_status"] == "NOT_APPROVED"
    assert res["execution_authorized"] is False
    assert res["is_settlement_approved"] is False
    assert res["is_offer_submitted"] is False
    assert res["is_idr_submitted"] is False
    assert res["payment_authorized"] is False


def test_py15_handles_missing_and_invalid_py14_output_safely():
    from backend.app.modules.payer_preidr.services.upstream_adapter_service import run_py15_for_workflow

    base_state = {
        "workflow_id": "wf-py14-missing",
        "organization_id": "11111111-1111-1111-1111-111111111111",
        "dispute": {"id": "D-15", "claimId": "CL-15", "provider": "Provider A"},
        "negotiation_config": config(offer=True),
        "eligibility_pathway_result": {
            "agent_id": "PY-07",
            "status": "ELIGIBLE",
            "selected_pathway": "FEDERAL_IDR",
            "federal_idr_eligibility": "ELIGIBLE",
            "review_required": False,
        },
        "deadline_compliance_result": {
            "agent_id": "PY-08",
            "status": "COMPLETED",
            "deadlines": [{"status": "UPCOMING", "explanation": "Test deadline"}],
            "review_required": False,
        },
        "financial_exposure_result": py12("PASS"),
    }
    res_missing = run_py15_for_workflow(base_state)
    assert res_missing["strategy"] == "NEGOTIATE"
    assert res_missing["py14_similar_dispute_context"] is None

    res_malformed = run_py15_for_workflow({**base_state, "similar_dispute_result": {"status": "BOGUS", "similar_disputes": "bad"}})
    assert res_malformed["strategy"] == "NEGOTIATE"
    assert res_malformed["py14_similar_dispute_context"] is None


def test_py15_enforces_py14_tenant_boundary_and_human_review():
    from pydantic import ValidationError
    from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import NegotiationAssessmentRequest

    mismatch_payload = base(**full_context(
        tenant_reference="11111111-1111-1111-1111-111111111111",
        py14_similar_dispute_context={
            "status": "MATCHES_FOUND",
            "match_count": 1,
            "tenant_reference": "22222222-2222-2222-2222-222222222222",
        },
    ))
    with pytest.raises(ValidationError, match="tenant_reference"):
        NegotiationAssessmentRequest.model_validate(mismatch_payload)

    mismatch = run_py15(mismatch_payload, config())
    assert mismatch.recommendation_status == "VALIDATION_ERROR"
    assert mismatch.validation_errors

    review_flagged = run_py15(
        base(**full_context(
            tenant_reference="11111111-1111-1111-1111-111111111111",
            py14_similar_dispute_context={
                "status": "MATCHES_FOUND",
                "match_count": 1,
                "historical_outcomes": ["SETTLED"],
                "review_required": True,
                "tenant_reference": "11111111-1111-1111-1111-111111111111",
            },
        )),
        config(),
    )
    assert review_flagged.human_review_required is True
    assert "PY-14 historical similarity requires human review" in review_flagged.human_review_reasons
    assert review_flagged.execution_authorized is False
    assert review_flagged.approval_status == "NOT_APPROVED"
