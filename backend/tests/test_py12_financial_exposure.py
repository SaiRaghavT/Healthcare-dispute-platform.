from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py12_financial_exposure import run_py12
from app.modules.payer_preidr.agents.py12_financial_exposure.rules import default_config
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import (
    AssessmentStatus, FinancialAssessmentRequest, PY12Config,
)


def payload(**overrides):
    data = {
        "dispute_id": "D-1",
        "financials": {"currency": "USD", "initial_payment": {
            "entry_id": "p1", "amount": "100.005", "currency": "USD"}},
        "scenarios": [],
    }
    data.update(overrides)
    return data


def full_costs():
    return {"administrative_fee": "1", "idre_fee": "2", "operating_cost": "3",
            "legal_cost": "4", "timing_cost": "5"}


def test_baseline_decimal_rounding_and_trace():
    result = run_py12(payload())
    assert result.current_payment_total == Decimal("100.01")
    assert result.baseline_exposure == Decimal("100.01")
    assert result.calculations[0].formula
    assert result.is_authorization is False


def test_initial_and_multiple_payments_and_adjustments_reconcile_once():
    data = payload()
    data["financials"].update({
        "additional_payments": [
            {"entry_id": "p2", "amount": "10", "currency": "USD"},
            {"entry_id": "p3", "amount": "5", "currency": "USD"}],
        "adjustments": [{"entry_id": "a1", "amount": "2", "currency": "USD", "kind": "increase"},
                        {"entry_id": "a2", "amount": "1", "currency": "USD", "kind": "decrease"}],
    })
    result = run_py12(data)
    assert result.current_payment_total == Decimal("116.01")


def test_settlement_and_idr_scenarios_are_costed_and_compared():
    scenarios = [
        {"scenario_id": "s", "scenario_type": "settlement", "proposed_settlement_amount": "80", "currency": "USD", **full_costs()},
        {"scenario_id": "i", "scenario_type": "idr", "potential_award_amount": "90", "currency": "USD", **full_costs()},
    ]
    result = run_py12(payload(scenarios=scenarios))
    assert result.scenarios[0].incremental_exposure == Decimal("95.00")
    assert result.scenarios[0].lifetime_exposure == Decimal("195.01")
    assert result.scenarios[0].total_exposure == Decimal("195.01")
    assert result.scenarios[0].delta_vs_baseline == Decimal("95.00")
    assert result.scenarios[1].incremental_exposure == Decimal("105.00")
    assert result.scenarios[1].total_exposure == Decimal("205.01")


@pytest.mark.parametrize("kind,kwargs", [
    ("correct_reprocess", {"corrected_payment_amount": "120"}),
    ("withdraw_close", {"potential_award_amount": "0"}),
    ("other", {"potential_award_amount": "15"}),
])
def test_other_scenario_types_supported(kind, kwargs):
    s = {"scenario_id": "x", "scenario_type": kind, "currency": "USD", **kwargs, **full_costs()}
    assert run_py12(payload(scenarios=[s])).scenarios[0].total_exposure is not None


def test_missing_cost_assumptions_remain_unknown_not_zero():
    s = {"scenario_id": "s", "scenario_type": "settlement", "proposed_settlement_amount": "10", "currency": "USD"}
    result = run_py12(payload(scenarios=[s]))
    assert result.scenarios[0].total_exposure is None
    assert "administrative_fee" in result.scenarios[0].missing_information
    assert result.status == AssessmentStatus.UNKNOWN


def test_partial_explicit_costs_do_not_create_false_total_and_close_requires_explicit_amount():
    settlement = {"scenario_id": "s", "scenario_type": "settlement", "proposed_settlement_amount": "10",
                  "currency": "USD", "administrative_fee": "2", "other_costs": [
                      {"name": "operations", "amount": "3", "currency": "USD"}]}
    close = {"scenario_id": "c", "scenario_type": "withdraw_close", "currency": "USD", **full_costs()}
    result = run_py12(payload(scenarios=[settlement, close]))
    assert result.scenarios[0].total_exposure is None
    assert result.scenarios[1].total_exposure is None
    assert "explicit_remaining_obligations_or_zero_amount" in result.scenarios[1].missing_information


def test_only_approved_enabled_interest_is_calculated():
    s = {"scenario_id": "s", "scenario_type": "idr", "potential_award_amount": "10", "currency": "USD", **full_costs(),
         "interest_or_penalty": {"annual_rate": "0.1", "days": 365, "principal": "100", "rule_id": "R",
         "rule_version": "v1", "source_reference": "approved-config", "approved": True, "enabled": True, "currency": "USD"}}
    # Caller-inline approval without an active governed rule in PY12Config is not authorized.
    unconfigured = run_py12(payload(scenarios=[s]))
    assert unconfigured.scenarios[0].costs == Decimal("15.00")
    assert unconfigured.scenarios[0].total_exposure == Decimal("125.01")
    assert any("omitted" in w for w in unconfigured.scenarios[0].warnings)

    cfg = {
        "allow_test_fixtures": True,
        "rules": [{
            "rule_id": "R", "rule_version": "v1", "name": "Test interest",
            "rule_kind": "interest_penalty", "annual_rate": "0.1", "currency": "USD",
            "approval_status": "approved", "enabled": True, "fixture_only": True,
            "source_reference": "approved-config",
        }],
    }
    result = run_py12(payload(scenarios=[s]), cfg)
    assert result.scenarios[0].costs == Decimal("25.00")
    assert result.scenarios[0].total_exposure == Decimal("135.01")
    assert any(x.calculation_name == "s_interest" for x in result.calculations)

    s["interest_or_penalty"]["approved"] = False
    result = run_py12(payload(scenarios=[s]), cfg)
    assert result.scenarios[0].costs == Decimal("15.00")
    assert result.scenarios[0].total_exposure == Decimal("125.01")
    assert any("omitted" in w for w in result.scenarios[0].warnings)


def test_production_rules_empty_and_unapproved_rule_not_selected():
    assert default_config().rules == []
    config = {"rules": [{"rule_id": "x", "rule_version": "1", "name": "test", "currency": "USD",
                         "source_reference": "x", "enabled": True, "approval_status": "draft"}]}
    result = run_py12(payload(), config)
    assert result.human_review_required
    assert any("not applied" in warning for warning in result.warnings)


def test_duplicate_records_currency_and_negative_values_rejected():
    data = payload()
    data["financials"]["additional_payments"] = [{"entry_id": "p1", "amount": "1", "currency": "USD"}]
    with pytest.raises(ValidationError): FinancialAssessmentRequest.model_validate(data)
    data = payload()
    data["financials"]["initial_payment"]["currency"] = "EUR"
    with pytest.raises(ValidationError): FinancialAssessmentRequest.model_validate(data)
    data = payload()
    data["financials"]["initial_payment"]["amount"] = "-1"
    with pytest.raises(ValidationError): FinancialAssessmentRequest.model_validate(data)


def test_duplicate_scenarios_and_currency_mismatch_rejected():
    base = {"scenario_id": "s", "scenario_type": "settlement", "proposed_settlement_amount": "2", "currency": "EUR"}
    with pytest.raises(ValidationError): FinancialAssessmentRequest.model_validate(payload(scenarios=[base]))
    with pytest.raises(ValidationError): FinancialAssessmentRequest.model_validate(payload(scenarios=[{**base, "currency": "USD"}, {**base, "currency": "USD"}]))


def test_optional_upstream_context_does_not_infer_eligibility():
    result = run_py12(payload(py07_eligibility={"assessment_status": "PASS", "potential_federal_idr_eligibility": True}))
    assert any("opaque" in w for w in result.warnings)
    assert result.human_review_required


def test_prediction_unavailable_unless_explicit_approved_and_eligible():
    result = run_py12(payload(prediction={"provenance": "model-x", "model_version": "v1", "win_probability": "0.9"}))
    assert result.prediction_status == "UNAVAILABLE"
    result = run_py12(payload(prediction={"provenance": "model-x", "model_version": "v1", "approved": True,
                                         "eligible": True, "win_probability": "0.9"}))
    assert result.prediction_status == "EXTERNALLY_SUPPLIED_REQUIRES_REVIEW"
    assert result.prediction.win_probability == Decimal("0.9")


def test_invalid_payload_and_graph_execution():
    result = run_py12({"dispute_id": "D"})
    assert result.status == AssessmentStatus.UNKNOWN
    assert result.validation_errors
    assert "LangGraph" not in result.validation_errors


def test_repeatability_and_authorization_statement():
    first, second = run_py12(payload()), run_py12(payload())
    assert first.current_payment_total == second.current_payment_total
    assert first.authorization_statement.startswith("No settlement")
    assert first.is_authorization is False
