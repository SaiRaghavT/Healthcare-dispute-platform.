from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import (
    FinancialConsolidationResult,
    RecoveryScenario,
    SavedFinancialConsolidation,
)
from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.schemas import (
    AlternativeOutcomeCosts,
    CreateNegotiationStrategy,
    FederalIdrComparisonRequest,
    NegotiationStrategyRequest,
)
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy import service, strategy
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.strategy import _offer_amounts
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.federal_idr import verify_federal_idr_window


def test_strategy_revision_cannot_reuse_another_organizations_record(monkeypatch):
    build = MagicMock()
    persist = MagicMock()
    monkeypatch.setattr(strategy, "build_strategy", build)
    monkeypatch.setattr(strategy, "append_strategy", persist)
    strategy_id = uuid4()
    previous = SimpleNamespace(organization_id=uuid4(), strategy_id=strategy_id)
    with pytest.raises(service.NegotiationStrategyBlocked, match="unavailable in this scope"):
        strategy.run_negotiation_strategy(
            None, request=SimpleNamespace(), organization_id=uuid4(),
            created_by=uuid4(), strategy_id=strategy_id, previous=previous,
        )
    build.assert_not_called()
    persist.assert_not_called()


@pytest.fixture
def comparison(monkeypatch):
    org = uuid4()
    saved = SavedFinancialConsolidation(
        consolidation_id=uuid4(), version=2, created_by=uuid4(), created_at=datetime.now(timezone.utc),
        result=FinancialConsolidationResult(
            organization_id=org, currency="USD", claims=(),
            total_billed_exposure="200.00", total_allowed="100.00", total_paid="80.00",
            total_underpayment_exposure="100.00", administrative_fees="10.00",
            arbitration_costs="5.00", net_projected_recovery="85.00",
            scenario_projections={"partial": RecoveryScenario(
                recovery_fraction="0.80", gross_projected_recovery="80.00", net_projected_recovery="65.00",
            )},
        ),
    )

    def get_consolidation(db, *, organization_id, consolidation_id, version):
        if (organization_id, consolidation_id, version) == (org, saved.consolidation_id, saved.version):
            return saved
        return None

    freshness = SimpleNamespace(status="CURRENT", issues=())
    monkeypatch.setattr(service, "get_consolidation", get_consolidation)
    monkeypatch.setattr(service, "check_consolidation_freshness", lambda *args, **kwargs: freshness)
    request = NegotiationStrategyRequest(
        consolidation_id=saved.consolidation_id, consolidation_version=2,
        alternative_scenario="partial", alternative_success_probability="0.50",
        proposed_settlement="30.00", currency="USD",
    )
    return org, request, freshness


@pytest.mark.parametrize(
    ("offer", "advantage", "higher_value"),
    [("30.00", "5.00", "SETTLEMENT"), ("25.00", "0.00", "EQUAL"), ("20.00", "-5.00", "ALTERNATIVE")],
)
def test_compares_settlement_to_explicit_alternative(comparison, offer, advantage, higher_value):
    org, request, _ = comparison
    request = request.model_copy(update={"proposed_settlement": Decimal(offer)})
    result = service.compare_settlement(None, request=request, authorized_organization_id=org)
    assert result.expected_net_alternative == Decimal("25.00")
    assert result.assumed_alternative_costs == Decimal("15.00")
    assert result.cost_source == "A12_FIXED_COSTS"
    assert result.settlement_advantage_over_alternative == Decimal(advantage)
    assert result.higher_expected_value == higher_value
    assert result.consolidation_id == request.consolidation_id
    assert result.consolidation_version == request.consolidation_version


@pytest.mark.parametrize(
    ("probability", "expected_cost", "expected_value"),
    [("0", "25.00", "-25.00"), ("0.5", "15.00", "25.00"), ("1", "5.00", "75.00")],
)
def test_outcome_specific_costs_apply_once_at_each_probability(
    comparison, probability, expected_cost, expected_value,
):
    org, request, _ = comparison
    request = request.model_copy(update={
        "alternative_success_probability": Decimal(probability),
        "alternative_outcome_costs": AlternativeOutcomeCosts(if_successful="5.00", if_unsuccessful="25.00"),
    })
    result = service.compare_settlement(None, request=request, authorized_organization_id=org)
    assert result.cost_source == "CALLER_OUTCOME_COSTS"
    assert result.alternative_net_if_successful == Decimal("75.00")
    assert result.alternative_net_if_unsuccessful == Decimal("-25.00")
    assert result.assumed_alternative_costs == Decimal(expected_cost)
    assert result.expected_net_alternative == Decimal(expected_value)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("consolidation_version", 1, "unavailable"),
        ("alternative_scenario", "missing", "scenario is absent"),
        ("currency", "EUR", "currency must match"),
    ],
)
def test_requires_exact_version_and_matching_inputs(comparison, field, value, message):
    org, request, _ = comparison
    with pytest.raises(service.NegotiationStrategyBlocked, match=message):
        service.compare_settlement(
            None, request=request.model_copy(update={field: value}), authorized_organization_id=org,
        )


def test_blocks_cross_organization_and_stale_results(comparison):
    org, request, freshness = comparison
    with pytest.raises(service.NegotiationStrategyBlocked, match="unavailable"):
        service.compare_settlement(None, request=request, authorized_organization_id=uuid4())
    freshness.status = "STALE"
    freshness.issues = (SimpleNamespace(detail="A newer A02 analysis is available."),)
    with pytest.raises(service.NegotiationStrategyBlocked, match="newer A02"):
        service.compare_settlement(None, request=request, authorized_organization_id=org)


def test_requires_decimal_probability_between_zero_and_one(comparison):
    _, request, _ = comparison
    for invalid_value in (0.5, "-0.01", "1.01"):
        with pytest.raises(ValidationError):
            NegotiationStrategyRequest.model_validate(
                request.model_dump() | {"alternative_success_probability": invalid_value}
            )


def test_offer_policy_rounds_floor_up_and_offers_down(comparison):
    org, request, _ = comparison
    request = CreateNegotiationStrategy.model_validate(request.model_dump() | {
        "dispute_id": uuid4(), "eligibility_determination_id": uuid4(), "deadline_assessment_id": uuid4(),
        "opening_fraction": "0.9", "target_fraction": "0.7",
        "alternative_outcome_costs": {"if_successful": "0.01", "if_unsuccessful": "0.00"},
    })
    result = service.compare_settlement(None, request=request, authorized_organization_id=org)
    scoped = SimpleNamespace(financial_comparison=result)
    assert _offer_amounts(request, scoped) == (Decimal("72.00"), Decimal("56.00"), Decimal("40.00"))
    with pytest.raises(service.NegotiationStrategyBlocked, match="below the confidential floor"):
        _offer_amounts(request.model_copy(update={"target_fraction": Decimal(".4")}), scoped)
    with pytest.raises(service.NegotiationStrategyBlocked, match="opening fraction"):
        _offer_amounts(request.model_copy(update={"opening_fraction": Decimal(".6")}), scoped)


@pytest.mark.parametrize("problem", [None, "ineligible", "stale", "projected", "cooling_off", "missing_evidence"])
def test_verified_federal_filing_window(comparison, problem):
    org, request, _ = comparison
    claim_id, receipt, trigger = uuid4(), uuid4(), uuid4()
    today = date(2026, 11, 26)
    request = FederalIdrComparisonRequest.model_validate(request.model_dump() | {
        "dispute_id": uuid4(), "eligibility_determination_id": uuid4(), "deadline_assessment_id": uuid4(),
        "alternative_outcome_costs": {"if_successful": "15", "if_unsuccessful": "100"},
    })
    deadline = {
        "claim_id": claim_id, "organization_id": org,
        "as_of_date": today - timedelta(days=1) if problem == "stale" else today,
        "statutory_regime": "FEDERAL_NSA", "dispute_type": "SINGLE",
        "assessment_status": "CALCULATED", "regulatory_rule_version": "TEST_RULE",
        "receipt_evidence_ref": receipt,
        "cooling_off_assessment": {"status": "ACTIVE_PROHIBITION" if problem == "cooling_off" else "NOT_APPLICABLE"},
        "milestones": [{
            "stage": "IDR_INITIATION", "is_projected": problem == "projected", "is_expired": False,
            "window_start_date": today, "due_date": today + timedelta(days=3),
            "applied_rule": {"verification_status": "VERIFIED"}, "trigger_evidence": {"event_id": trigger},
        }],
    }
    db = MagicMock()
    db.execute.side_effect = [
        SimpleNamespace(scalar_one_or_none=lambda: None if problem == "ineligible" else "TEST_A05"),
        SimpleNamespace(one_or_none=lambda: SimpleNamespace(result=deadline, inputs={}, checked_on=today)),
        [] if problem == "missing_evidence" else [
            SimpleNamespace(event_id=receipt, event_type="INITIAL_PAYMENT_RECEIVED"),
            SimpleNamespace(event_id=trigger, event_type="OPEN_NEGOTIATION_CLOSED"),
        ],
    ]
    if problem is None:
        result = verify_federal_idr_window(db, request=request, organization_id=org, claim_id=claim_id)
        assert result["filing_window_start"] == today
        assert result["eligibility_rule_version"] == "TEST_A05"
    else:
        with pytest.raises(service.NegotiationStrategyBlocked):
            verify_federal_idr_window(db, request=request, organization_id=org, claim_id=claim_id)
