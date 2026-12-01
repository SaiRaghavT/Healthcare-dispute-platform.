"""Stage 2 safety & calculation regression tests for PY-12 Financial Exposure."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py12_financial_exposure import run_py12
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import (
    AssessmentStatus,
    FinancialAssessmentRequest,
    PY12Config,
)
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import Dimension, ReadinessStatus


def base_payload(**overrides):
    data = {
        "dispute_id": "D-PY12-S2",
        "correlation_id": "corr-py12-s2",
        "assessment_timestamp": "2026-11-30T12:00:00+00:00",
        "financials": {
            "currency": "USD",
            "initial_payment": {
                "entry_id": "pay-1",
                "amount": "100.00",
                "currency": "USD",
                "kind": "payment",
                "source_reference": "remit://claim-1/pay-1",
            },
            "source_references": ["remit://claim-1"],
        },
        "scenarios": [],
    }
    data.update(overrides)
    return data


def zero_costs():
    return {
        "administrative_fee": "0",
        "idre_fee": "0",
        "operating_cost": "0",
        "legal_cost": "0",
        "timing_cost": "0",
    }


def governed_interest_config(*, fixture_only=True, allow_test_fixtures=True, approval_status="approved", enabled=True):
    return {
        "ruleset_version": "py12-test-v1",
        "allow_test_fixtures": allow_test_fixtures,
        "rules": [
            {
                "rule_id": "INT-TEST-1",
                "rule_version": "v1",
                "name": "Synthetic test interest rule",
                "rule_kind": "interest_penalty",
                "annual_rate": "0.1",
                "currency": "USD",
                "effective_from": "2026-01-01",
                "effective_to": "2026-12-31",
                "approval_status": approval_status,
                "enabled": enabled,
                "source_reference": "https://example.invalid/rules/int-1",
                "source_pinpoint": "sec-1",
                "owner": "finance-owner",
                "approver": "finance-approver",
                "approval_reference": "APR-2026-001",
                "approved_at": "2026-01-01T00:00:00+00:00",
                "fixture_only": fixture_only,
            }
        ],
    }


def test_adjustment_cannot_use_payment_kind_and_additional_payment_cannot_decrease():
    bad_adj = base_payload()
    bad_adj["financials"]["adjustments"] = [
        {"entry_id": "adj-1", "amount": "25.00", "currency": "USD"}
    ]
    with pytest.raises(ValidationError):
        FinancialAssessmentRequest.model_validate(bad_adj)

    bad_add = base_payload()
    bad_add["financials"]["additional_payments"] = [
        {"entry_id": "pay-2", "amount": "25.00", "currency": "USD", "kind": "decrease"}
    ]
    with pytest.raises(ValidationError):
        FinancialAssessmentRequest.model_validate(bad_add)


def test_negative_net_payments_produce_conflict_not_pass_or_inflated_remaining():
    data = base_payload()
    data["financials"]["disputed_amount"] = "200.00"
    data["financials"]["adjustments"] = [
        {"entry_id": "adj-1", "amount": "150.00", "currency": "USD", "kind": "decrease"}
    ]
    result = run_py12(data)
    assert result.status == AssessmentStatus.CONFLICT
    assert "negative_net_payment_total" in result.conflict_codes
    assert result.baseline_exposure is None
    assert result.human_review_required


def test_adjustments_without_payment_entries_never_derive_remaining_or_baseline():
    data = base_payload()
    data["financials"].pop("initial_payment")
    data["financials"]["disputed_amount"] = "200.00"
    data["financials"]["adjustments"] = [
        {"entry_id": "adj-1", "amount": "20.00", "currency": "USD", "kind": "decrease"}
    ]
    result = run_py12(data)
    assert result.status == AssessmentStatus.UNKNOWN
    assert result.current_payment_total is None
    assert result.baseline_exposure is None
    assert result.remaining_disputed_amount is None
    assert "financials.initial_payment_or_additional_payments" in result.missing_information


def test_precision_avoids_intermediate_rounding_drift_and_handles_large_decimals():
    data = base_payload()
    data["financials"]["initial_payment"] = {
        "entry_id": "pay-1",
        "amount": "100.004",
        "currency": "USD",
        "kind": "payment",
        "source_reference": "remit://1",
    }
    data["financials"]["additional_payments"] = [
        {
            "entry_id": "pay-2",
            "amount": "0.004",
            "currency": "USD",
            "kind": "payment",
            "source_reference": "remit://2",
        }
    ]
    data["financials"]["disputed_amount"] = "300.012"
    result = run_py12(data)
    # Exact payments: 100.004 + 0.004 = 100.008 -> 100.01 (not 100.00 + 0.00 = 100.00)
    assert result.current_payment_total == Decimal("100.01")
    # Exact remaining: 300.012 - 100.008 = 200.004 -> 200.00 (and rounded consistently)
    assert result.remaining_disputed_amount == Decimal("200.00")

    # Large magnitude Decimal must not fail quantize context precision
    large = base_payload()
    large["financials"]["initial_payment"]["amount"] = "12345678901234567890123456.784"
    large_res = run_py12(large)
    assert large_res.current_payment_total == Decimal("12345678901234567890123456.78")


def test_consistency_conflicts_detected_for_billed_allowed_disputed_remaining():
    # allowed > billed -> CONFLICT
    data = base_payload()
    data["financials"]["billed_amount"] = "100.00"
    data["financials"]["allowed_amount"] = "120.00"
    res = run_py12(data)
    assert res.status == AssessmentStatus.CONFLICT
    assert "allowed_exceeds_billed_amount" in res.conflict_codes

    # remaining > disputed -> CONFLICT
    data2 = base_payload()
    data2["financials"]["disputed_amount"] = "100.00"
    data2["financials"]["remaining_disputed_amount"] = "150.00"
    res2 = run_py12(data2)
    assert res2.status == AssessmentStatus.CONFLICT
    assert "remaining_disputed_exceeds_disputed_amount" in res2.conflict_codes


def test_incremental_vs_lifetime_and_not_applicable_costs():
    data = base_payload(
        scenarios=[
            {
                "scenario_id": "base-1",
                "scenario_type": "baseline",
                "currency": "USD",
                "not_applicable_costs": [
                    "administrative_fee",
                    "idre_fee",
                    "operating_cost",
                    "legal_cost",
                    "timing_cost",
                ],
            },
            {
                "scenario_id": "settle-inc",
                "scenario_type": "settlement",
                "proposed_settlement_amount": "80.00",
                "currency": "USD",
                **zero_costs(),
                "administrative_fee": "5.00",
            },
            {
                "scenario_id": "reproc-1",
                "scenario_type": "correct_reprocess",
                "corrected_payment_amount": "120.00",
                "currency": "USD",
                **zero_costs(),
                "operating_cost": "3.00",
            },
        ]
    )
    result = run_py12(data)
    base_s, settle_s, reproc_s = result.scenarios

    assert base_s.status == AssessmentStatus.PASS
    assert base_s.historical_payments == Decimal("100.00")
    assert base_s.incremental_exposure == Decimal("0.00")
    assert base_s.lifetime_exposure == Decimal("100.00")
    assert base_s.total_exposure == Decimal("100.00")
    assert base_s.delta_vs_baseline == Decimal("0.00")

    assert settle_s.historical_payments == Decimal("100.00")
    assert settle_s.incremental_payment == Decimal("80.00")
    assert settle_s.costs == Decimal("5.00")
    assert settle_s.incremental_exposure == Decimal("85.00")
    assert settle_s.lifetime_exposure == Decimal("185.00")
    assert settle_s.total_exposure == Decimal("185.00")
    assert settle_s.delta_vs_baseline == Decimal("85.00")

    assert reproc_s.historical_payments == Decimal("100.00")
    assert reproc_s.incremental_payment == Decimal("20.00")
    assert reproc_s.costs == Decimal("3.00")
    assert reproc_s.incremental_exposure == Decimal("23.00")
    assert reproc_s.lifetime_exposure == Decimal("123.00")
    assert reproc_s.total_exposure == Decimal("123.00")
    assert reproc_s.delta_vs_baseline == Decimal("23.00")


def test_input_validation_currency_float_naive_timestamp_and_rule_governance():
    # Naive timestamp rejected
    with pytest.raises(ValidationError):
        FinancialAssessmentRequest.model_validate(
            base_payload(assessment_timestamp="2026-11-30T12:00:00")
        )

    # Lowercase currency normalized on ExplicitCost & ScenarioAssumption
    req = FinancialAssessmentRequest.model_validate(
        base_payload(
            scenarios=[
                {
                    "scenario_id": "s1",
                    "scenario_type": "settlement",
                    "proposed_settlement_amount": "10",
                    "currency": "usd",
                    **zero_costs(),
                    "other_costs": [{"name": "misc", "amount": "1", "currency": "usd"}],
                }
            ]
        )
    )
    assert req.scenarios[0].currency == "USD"
    assert req.scenarios[0].other_costs[0].currency == "USD"

    # Binary float rejected on monetary fields
    bad_float = base_payload()
    bad_float["financials"]["initial_payment"]["amount"] = 100.5
    with pytest.raises(ValidationError):
        FinancialAssessmentRequest.model_validate(bad_float)

    # Production approved FinancialRule without governance metadata rejected
    with pytest.raises(ValidationError):
        PY12Config.model_validate(
            {
                "rules": [
                    {
                        "rule_id": "PROD-1",
                        "rule_version": "1",
                        "name": "Missing approver",
                        "currency": "USD",
                        "approval_status": "approved",
                        "enabled": True,
                        "source_reference": "https://example.invalid/r",
                        "fixture_only": False,
                    }
                ]
            }
        )


def test_caller_inline_approved_interest_is_not_authorized_without_governed_rule():
    scenario = {
        "scenario_id": "s-int",
        "scenario_type": "idr",
        "potential_award_amount": "10.00",
        "currency": "USD",
        **zero_costs(),
        "interest_or_penalty": {
            "annual_rate": "0.1",
            "days": 365,
            "principal": "100.00",
            "rule_id": "INT-TEST-1",
            "rule_version": "v1",
            "source_reference": "caller-claimed",
            "approved": True,
            "enabled": True,
            "currency": "USD",
        },
    }
    # Without governed rule in PY12Config, caller approved=True must NOT add interest
    unapproved = run_py12(base_payload(scenarios=[scenario]))
    assert unapproved.scenarios[0].costs == Decimal("0.00")
    assert unapproved.scenarios[0].total_exposure == Decimal("110.00")
    assert "unapproved_or_unconfigured_interest_rule" in unapproved.human_review_reasons

    # With active approved fixture rule + allow_test_fixtures=True, interest IS applied
    approved = run_py12(base_payload(scenarios=[scenario]), governed_interest_config())
    assert approved.scenarios[0].costs == Decimal("10.00")
    assert approved.scenarios[0].total_exposure == Decimal("120.00")


def test_py12_derived_remaining_dispute_is_not_misclassified_as_conflict_by_py16():
    data = base_payload()
    data["financials"]["disputed_amount"] = "250.00"
    py12_res = run_py12(data)
    assert py12_res.status == AssessmentStatus.NEEDS_REVIEW
    assert py12_res.remaining_disputed_amount == Decimal("150.00")

    py16_res = run_py16(
        {
            "dispute_id": "D-PY12-S2",
            "py12_financial_result": py12_res.model_dump(mode="json"),
        }
    )
    fin_dim = next(d for d in py16_res.dimensions if d.dimension == Dimension.FINANCIAL)
    assert fin_dim.status != ReadinessStatus.CONFLICT
    assert fin_dim.status.value == "REQUIRES_REVIEW"


def test_provenance_source_references_and_timing_days_retained():
    data = base_payload(
        scenarios=[
            {
                "scenario_id": "s-meta",
                "scenario_type": "settlement",
                "proposed_settlement_amount": "50.00",
                "currency": "USD",
                "timing_days": 30,
                "source_references": ["offer://1"],
                **zero_costs(),
            }
        ]
    )
    result = run_py12(data)
    assert "remit://claim-1" in result.source_references
    assert "remit://claim-1/pay-1" in result.source_references
    assert "offer://1" in result.source_references
    assert any("timing_days=30" in " ".join(c.assumptions) for c in result.calculations)


def test_mutated_rule_governance_and_effective_dates_are_enforced():
    from app.modules.payer_preidr.agents.py12_financial_exposure.rules import select_rules

    cfg = PY12Config.model_validate(
        governed_interest_config(fixture_only=False, allow_test_fixtures=False)
    )
    # Post-construction mutation removing approver must not stay executable
    cfg.rules[0].approver = None
    active, ignored = select_rules(cfg, as_of=date(2026, 11, 30))
    assert active == []
    assert ignored == ["INT-TEST-1"]

    scenario = {
        "scenario_id": "s-mut",
        "scenario_type": "idr",
        "potential_award_amount": "10.00",
        "currency": "USD",
        **zero_costs(),
        "interest_or_penalty": {
            "annual_rate": "0.1",
            "days": 365,
            "principal": "100.00",
            "rule_id": "INT-TEST-1",
            "rule_version": "v1",
            "source_reference": "https://example.invalid/rules/int-1",
            "approved": True,
            "enabled": True,
            "currency": "USD",
        },
    }
    res = run_py12(base_payload(scenarios=[scenario]), cfg)
    assert res.status == AssessmentStatus.UNKNOWN
    assert res.validation_errors
    assert res.scenarios == []

    # Out-of-effective-window rule must not apply
    expired_res = run_py12(
        base_payload(assessment_timestamp="2027-01-15T12:00:00+00:00", scenarios=[scenario]),
        governed_interest_config(),
    )
    assert expired_res.scenarios[0].costs == Decimal("0.00")
    assert "financial_rules_ignored" in expired_res.human_review_reasons


def test_reprocessing_downward_recovery_and_trace_reconciliation():
    data = base_payload(
        scenarios=[
            {
                "scenario_id": "reproc-down",
                "scenario_type": "correct_reprocess",
                "corrected_payment_amount": "75.00",
                "currency": "USD",
                **zero_costs(),
                "operating_cost": "5.00",
            }
        ]
    )
    res = run_py12(data)
    sc = res.scenarios[0]
    assert sc.historical_payments == Decimal("100.00")
    assert sc.incremental_payment == Decimal("-25.00")
    assert sc.costs == Decimal("5.00")
    assert sc.incremental_exposure == Decimal("-20.00")
    assert sc.lifetime_exposure == Decimal("80.00")
    assert sc.delta_vs_baseline == Decimal("-20.00")
    assert "scenario_implies_payment_reduction_or_recovery" in res.human_review_reasons

    diff_trace = next(t for t in res.calculations if t.calculation_name == "reproc-down_payment_difference")
    total_trace = next(t for t in res.calculations if t.calculation_name == "reproc-down_total_exposure")
    assert diff_trace.result == Decimal("-25.00")
    assert total_trace.result == Decimal("80.00")


def test_not_applicable_cost_conflict_and_bounded_request_safety():
    bad_na = base_payload(
        scenarios=[
            {
                "scenario_id": "s-na",
                "scenario_type": "baseline",
                "currency": "USD",
                "idre_fee": "10.00",
                "not_applicable_costs": ["idre_fee"],
            }
        ]
    )
    with pytest.raises(ValidationError):
        FinancialAssessmentRequest.model_validate(bad_na)

    too_many = base_payload(
        scenarios=[
            {
                "scenario_id": f"s-{i}",
                "scenario_type": "baseline",
                "currency": "USD",
                **zero_costs(),
            }
            for i in range(105)
        ]
    )
    fallback = run_py12(too_many)
    assert fallback.status == AssessmentStatus.UNKNOWN
    assert fallback.validation_errors
