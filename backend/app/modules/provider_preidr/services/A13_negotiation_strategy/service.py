from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.schemas import (
    FederalIdrComparison,
    FederalIdrComparisonRequest,
    NegotiationFinancialComparison,
    NegotiationStrategyRequest,
)
from backend.app.modules.provider_preidr.services.A12_financial_analysis.repository import get_consolidation
from backend.app.modules.provider_preidr.services.A12_financial_analysis.service import (
    check_consolidation_freshness,
)


class NegotiationStrategyBlocked(ValueError):
    """The requested negotiation comparison has unavailable or stale inputs."""


def compare_settlement(
    db: Session, *, request: NegotiationStrategyRequest, authorized_organization_id: UUID,
) -> NegotiationFinancialComparison:
    """Compare a proposed net settlement against a modeled alternative for the same claims.

    The caller supplies the chance of success. Failure assumes no gross recovery.
    Both outcomes use A12's total costs unless separate costs are supplied.
    """
    result = _current_financial_result(db, request, authorized_organization_id)
    return _compare(request, result, authorized_organization_id)


def _current_financial_result(db, request, authorized_organization_id):
    saved = get_consolidation(
        db,
        organization_id=authorized_organization_id,
        consolidation_id=request.consolidation_id,
        version=request.consolidation_version,
    )
    if saved is None or saved.result.organization_id != authorized_organization_id:
        raise NegotiationStrategyBlocked("The requested A12 result version is unavailable for this organization.")

    freshness = check_consolidation_freshness(
        db, saved=saved, authorized_organization_id=authorized_organization_id,
    )
    if freshness.status != "CURRENT":
        reasons = "; ".join(dict.fromkeys(issue.detail for issue in freshness.issues))
        raise NegotiationStrategyBlocked(f"The requested A12 result version is stale. {reasons}")

    return saved.result


def _compare(request, result, authorized_organization_id):
    if request.currency != result.currency:
        raise NegotiationStrategyBlocked("The settlement currency must match the saved A12 result.")
    scenario = result.scenario_projections.get(request.alternative_scenario)
    if scenario is None:
        raise NegotiationStrategyBlocked("The selected recovery scenario is absent from this A12 version.")

    # A12 sums up to 100 stored 18-digit amounts, then applies a scenario
    # fraction. A13 applies a second fraction of up to eight decimal places.
    with localcontext() as context:
        context.prec = 40
        if request.alternative_outcome_costs is None:
            success_cost = failure_cost = result.administrative_fees + result.arbitration_costs
            cost_source = "A12_FIXED_COSTS"
        else:
            success_cost = request.alternative_outcome_costs.if_successful
            failure_cost = request.alternative_outcome_costs.if_unsuccessful
            cost_source = "CALLER_OUTCOME_COSTS"
        probability = request.alternative_success_probability
        failure_probability = Decimal(1) - probability
        costs = success_cost * probability + failure_cost * failure_probability
        success_net = scenario.gross_projected_recovery - success_cost
        failure_net = -failure_cost
        expected = success_net * probability + failure_net * failure_probability
        advantage = request.proposed_settlement - expected
    higher_value = "EQUAL"
    if advantage > 0:
        higher_value = "SETTLEMENT"
    elif advantage < 0:
        higher_value = "ALTERNATIVE"
    return NegotiationFinancialComparison(
        consolidation_id=request.consolidation_id,
        consolidation_version=request.consolidation_version,
        organization_id=authorized_organization_id,
        currency=result.currency,
        alternative_scenario=request.alternative_scenario,
        alternative_success_probability=request.alternative_success_probability,
        alternative_gross_recovery_if_successful=scenario.gross_projected_recovery,
        assumed_alternative_costs=costs,
        alternative_cost_if_successful=success_cost,
        alternative_cost_if_unsuccessful=failure_cost,
        alternative_net_if_successful=success_net,
        alternative_net_if_unsuccessful=failure_net,
        cost_source=cost_source,
        expected_net_alternative=expected,
        proposed_settlement=request.proposed_settlement,
        settlement_advantage_over_alternative=advantage,
        higher_expected_value=higher_value,
    )


def compare_federal_idr(
    db: Session, *, request: FederalIdrComparisonRequest, authorized_organization_id: UUID,
) -> FederalIdrComparison:
    """Evaluate an as-yet-unfiled, single-claim Federal IDR alternative."""
    from .federal_idr import verify_federal_idr_window

    result = _current_financial_result(db, request, authorized_organization_id)
    if len(result.claims) != 1:
        raise NegotiationStrategyBlocked("Federal IDR comparison currently requires one canonical claim.")
    claim_id = result.claims[0].reference.claim_id
    verified = verify_federal_idr_window(
        db, request=request, organization_id=authorized_organization_id, claim_id=claim_id,
    )
    return FederalIdrComparison(
        claim_id=claim_id,
        dispute_id=request.dispute_id,
        eligibility_determination_id=request.eligibility_determination_id,
        deadline_assessment_id=request.deadline_assessment_id,
        financial_comparison=_compare(request, result, authorized_organization_id),
        **verified,
    )
