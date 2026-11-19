"""Pydantic schemas for Agent A06: Deadline Intelligence Engine.

Adheres strictly to the 15-Agent Architecture contract, 45 CFR § 149 statutory timelines,
and CMS Federal IDR Operations Rules (2024-2026).
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DisputeType(str, Enum):
    """Classification of IDR dispute (single item vs batched items)."""

    SINGLE = "SINGLE"
    BATCHED = "BATCHED"


class RegulatoryRuleVersion(str, Enum):
    """Applicable version of the statutory and regulatory framework."""

    NSA_2022_INTERIM = "NSA_2022_INTERIM"
    NSA_2024_REVISED = "NSA_2024_REVISED"
    NSA_2026_OPERATIONS = "NSA_2026_OPERATIONS"


class DeadlineStage(str, Enum):
    """Statutory stages across the dispute lifecycle."""

    OPEN_NEGOTIATION_INITIATION = "OPEN_NEGOTIATION_INITIATION"  # Window to submit notice via Portal
    OPEN_NEGOTIATION_PERIOD = "OPEN_NEGOTIATION_PERIOD"          # 30-business-day negotiation period
    IDR_INITIATION = "IDR_INITIATION"                            # 4 business days post open negotiation
    ENTITY_SELECTION = "ENTITY_SELECTION"                        # 3 business days joint selection
    ELIGIBILITY_REVIEW = "ELIGIBILITY_REVIEW"                    # 5 business days IDRE review
    OFFER_SUBMISSION = "OFFER_SUBMISSION"                        # 10 business days from entity selection
    PAYMENT_DETERMINATION = "PAYMENT_DETERMINATION"              # 30 business days from entity selection
    COOLING_OFF_PROHIBITION = "COOLING_OFF_PROHIBITION"          # Post-determination lockout
    COOLING_OFF_SUBSEQUENT_WINDOW = "COOLING_OFF_SUBSEQUENT_WINDOW"  # Subsequent filing window


class DeadlineUrgency(str, Enum):
    """Urgency classification based on business days remaining."""

    EXPIRED = "EXPIRED"        # Business days remaining < 0
    CRITICAL = "CRITICAL"      # 0 <= Business days remaining <= 3
    WARNING = "WARNING"        # 4 <= Business days remaining <= 10
    HEALTHY = "HEALTHY"        # Business days remaining > 10


class CalculationBasis(str, Enum):
    """Whether statutory duration measures business days or calendar days."""

    BUSINESS_DAYS = "BUSINESS_DAYS"
    CALENDAR_DAYS = "CALENDAR_DAYS"


class CoolingOffStatus(str, Enum):
    """Status of cooling-off period under 45 CFR § 149.510(c)(4)(vi)."""

    NOT_APPLICABLE = "NOT_APPLICABLE"              # No prior determination exists
    ACTIVE_PROHIBITION = "ACTIVE_PROHIBITION"      # In statutory lockout; submission prohibited
    ELIGIBLE_FOR_SUBSEQUENT_IDR = "ELIGIBLE_FOR_SUBSEQUENT_IDR"  # Lockout expired, subsequent window open
    SUBSEQUENT_WINDOW_EXPIRED = "SUBSEQUENT_WINDOW_EXPIRED"      # Permitted subsequent window expired


class PriorDisputeReference(BaseModel):
    """Details regarding an earlier IDR determination for the same payer/service."""

    model_config = ConfigDict(frozen=True)

    prior_dispute_id: Optional[str] = None
    prior_determination_date: date
    prior_dispute_type: DisputeType = DisputeType.SINGLE
    same_payer_party: bool = True
    overlapping_service_code: bool = True


class CoolingOffAssessment(BaseModel):
    """Comprehensive evaluation of the statutory cooling-off period."""

    model_config = ConfigDict(frozen=True)

    status: CoolingOffStatus
    prior_dispute_type: Optional[DisputeType] = None
    determination_date: Optional[date] = None
    prohibition_duration: int = 0
    prohibition_basis: CalculationBasis = CalculationBasis.CALENDAR_DAYS
    prohibition_end_date: Optional[date] = None
    is_prohibited: bool = False
    subsequent_window_duration: int = 0
    subsequent_window_basis: CalculationBasis = CalculationBasis.BUSINESS_DAYS
    subsequent_window_end_date: Optional[date] = None
    business_days_remaining_in_window: Optional[int] = None
    statutory_citation: str = "45 CFR § 149.510(c)(4)(vi)"
    explanation: str


class DeadlineMilestone(BaseModel):
    """Individual statutory deadline milestone in dispute resolution."""

    model_config = ConfigDict(frozen=True)

    stage: DeadlineStage
    milestone_name: str
    statutory_duration: int
    calculation_basis: CalculationBasis
    trigger_event: str
    trigger_date: date
    due_date: date
    business_days_remaining: int
    calendar_days_remaining: int
    urgency: DeadlineUrgency
    statutory_citation: str
    is_expired: bool
    description: str


class A06DeadlineRequest(BaseModel):
    """Request payload for evaluating dispute deadlines for a claim."""

    model_config = ConfigDict(extra="ignore")

    claim_id: UUID
    organization_id: UUID
    remittance_date: date  # Initial payment or notice of denial receipt date
    dispute_type: DisputeType = DisputeType.SINGLE
    regulatory_rule_version: RegulatoryRuleVersion = RegulatoryRuleVersion.NSA_2026_OPERATIONS
    statutory_regime: str = "FEDERAL_NSA"  # FEDERAL_NSA or SPECIFIED_STATE_LAW
    state_of_service: Optional[str] = None
    # Portal event timestamps
    open_negotiation_notice_date: Optional[date] = None  # Date notice submitted in CMS Portal
    open_negotiation_end_date: Optional[date] = None
    idr_initiation_date: Optional[date] = None
    idr_entity_selection_date: Optional[date] = None
    # Prior dispute reference for cooling-off evaluation
    prior_dispute: Optional[PriorDisputeReference] = None
    # Evaluation reference date (defaults to current date if omitted)
    as_of_date: Optional[date] = None
    include_llm_narrative: bool = True


class A06DeadlineOutput(BaseModel):
    """Handoff contract emitted by Agent A06: Deadline Intelligence."""

    model_config = ConfigDict(frozen=True)

    agent_id: str = "A06_DEADLINE_INTELLIGENCE"
    claim_id: UUID
    organization_id: UUID
    trigger_date: date
    statutory_regime: str
    state_of_service: Optional[str]
    dispute_type: DisputeType
    regulatory_rule_version: RegulatoryRuleVersion
    current_dispute_stage: DeadlineStage
    milestones: List[DeadlineMilestone]
    cooling_off_assessment: CoolingOffAssessment
    next_deadline_name: Optional[str]
    next_deadline_date: Optional[date]
    business_days_to_next_deadline: Optional[int]
    overall_urgency: DeadlineUrgency
    is_expired: bool
    holidays_observed_in_window: List[str]
    llm_enhanced: bool
    procedural_narrative: str
    recommended_actions: List[str]
    evaluated_at: datetime
