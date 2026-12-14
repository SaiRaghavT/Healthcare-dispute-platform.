from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import Cost, Fraction
from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import PayerProfileReference


class StrategyModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AlternativeOutcomeCosts(StrategyModel):
    """Reviewer-supplied total costs for each outcome, after any assumed refunds."""

    if_successful: Cost
    if_unsuccessful: Cost


class NegotiationStrategyRequest(StrategyModel):
    consolidation_id: UUID
    consolidation_version: int = Field(ge=1)
    alternative_scenario: str = Field(min_length=1)
    alternative_success_probability: Fraction
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    proposed_settlement: Cost
    alternative_outcome_costs: AlternativeOutcomeCosts | None = None


class NegotiationFinancialComparison(StrategyModel):
    consolidation_id: UUID
    consolidation_version: int
    organization_id: UUID
    currency: str
    alternative_scenario: str
    alternative_success_probability: Decimal
    alternative_gross_recovery_if_successful: Decimal
    assumed_alternative_costs: Decimal
    alternative_cost_if_successful: Decimal
    alternative_cost_if_unsuccessful: Decimal
    alternative_net_if_successful: Decimal
    alternative_net_if_unsuccessful: Decimal
    cost_source: Literal["A12_FIXED_COSTS", "CALLER_OUTCOME_COSTS"]
    expected_net_alternative: Decimal
    proposed_settlement: Decimal
    settlement_advantage_over_alternative: Decimal
    higher_expected_value: Literal["SETTLEMENT", "ALTERNATIVE", "EQUAL"]


class FederalIdrComparisonRequest(NegotiationStrategyRequest):
    dispute_id: UUID | None = None
    eligibility_determination_id: UUID
    deadline_assessment_id: UUID
    alternative_outcome_costs: AlternativeOutcomeCosts


class FederalIdrComparison(StrategyModel):
    claim_id: UUID
    dispute_id: UUID | None = None
    eligibility_determination_id: UUID
    deadline_assessment_id: UUID
    eligibility_rule_version: str
    deadline_rule_version: str
    filing_window_start: date
    filing_window_end: date
    checked_on: date
    financial_comparison: NegotiationFinancialComparison


class CreateNegotiationStrategy(FederalIdrComparisonRequest):
    """Offer policy fractions of the selected scenario's gross recovery."""

    opening_fraction: Fraction
    target_fraction: Fraction
    a04_assessment_id: UUID | None = None
    a10_assessment_id: UUID | None = None
    a14_profile: PayerProfileReference | None = None


class ReviseNegotiationStrategy(CreateNegotiationStrategy):
    expected_version: int = Field(ge=1)


class StrategyTalkingPoint(StrategyModel):
    agent: Literal["A04", "A05", "A06", "A10", "A14"]
    result_id: UUID
    result_version: int | None = None
    statement: str
    source_document_ids: tuple[UUID, ...] = ()


class NegotiationStrategy(StrategyModel):
    schema_version: Literal["1.0"] = "1.0"
    strategy_id: UUID
    version: int
    organization_id: UUID
    claim_id: UUID
    dispute_id: UUID | None = None
    created_by: UUID
    created_at: datetime
    currency: str
    recommended_opening_offer: Decimal
    target_settlement_amount: Decimal
    consolidation_id: UUID
    consolidation_version: int
    eligibility_determination_id: UUID
    deadline_assessment_id: UUID
    a04_assessment_id: UUID | None = None
    a10_assessment_id: UUID | None = None
    a14_profile: PayerProfileReference | None = None
    talking_points: tuple[StrategyTalkingPoint, ...]
    draft_negotiation_message: str


class ConfidentialStrategyTerms(StrategyModel):
    strategy_id: UUID
    version: int
    currency: str
    minimum_acceptable_amount: Decimal
    comparison: FederalIdrComparison
    opening_fraction: Decimal
    target_fraction: Decimal
