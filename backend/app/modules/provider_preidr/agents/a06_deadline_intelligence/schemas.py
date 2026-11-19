"""Pydantic schemas for Agent A06: Deadline Intelligence.

Adheres strictly to the 15-Agent Architecture contract and 45 CFR § 149 statutory timelines.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DeadlineStage(str, Enum):
    """Statutory stages in the Federal IDR / No Surprises Act dispute lifecycle."""

    OPEN_NEGOTIATION = "OPEN_NEGOTIATION"
    IDR_INITIATION = "IDR_INITIATION"
    ENTITY_SELECTION = "ENTITY_SELECTION"
    OFFER_SUBMISSION = "OFFER_SUBMISSION"
    COOLING_OFF_PERIOD = "COOLING_OFF_PERIOD"


class DeadlineUrgency(str, Enum):
    """Urgency classification based on business days remaining."""

    EXPIRED = "EXPIRED"        # Business days remaining < 0
    CRITICAL = "CRITICAL"      # 0 <= Business days remaining <= 3
    WARNING = "WARNING"        # 4 <= Business days remaining <= 10
    HEALTHY = "HEALTHY"        # Business days remaining > 10


class CalculationBasis(str, Enum):
    """Whether the statutory timeline measures business days or calendar days."""

    BUSINESS_DAYS = "BUSINESS_DAYS"
    CALENDAR_DAYS = "CALENDAR_DAYS"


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
    # Trigger date: Date of initial payment or notice of denial (EOB/835 remittance date)
    remittance_date: date
    statutory_regime: str = "FEDERAL_NSA"  # FEDERAL_NSA or SPECIFIED_STATE_LAW
    state_of_service: Optional[str] = None
    # Optional existing milestone timestamps to accurately position the dispute stage
    open_negotiation_start_date: Optional[date] = None
    open_negotiation_end_date: Optional[date] = None
    idr_initiation_date: Optional[date] = None
    idr_entity_selection_date: Optional[date] = None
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
    current_dispute_stage: DeadlineStage
    milestones: List[DeadlineMilestone]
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
