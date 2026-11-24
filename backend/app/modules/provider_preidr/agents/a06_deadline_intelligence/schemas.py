"""Pydantic schemas for Agent A06: Deadline Intelligence Engine.

Adheres strictly to the 15-Agent Architecture contract, 45 CFR § 149 statutory timelines,
and CMS Federal IDR Operations Rules (2024-2026).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DisputeType(str, Enum):
    """Classification of IDR dispute (single item vs batched items)."""

    SINGLE = "SINGLE"
    BATCHED = "BATCHED"
    BUNDLED = "BUNDLED"


class RegulatoryRuleVersion(str, Enum):
    """Applicable version of the statutory and regulatory framework."""

    NSA_2022_INTERIM = "NSA_2022_INTERIM"
    NSA_2024_REVISED = "NSA_2024_REVISED"
    NSA_2026_OPERATIONS = "NSA_2026_OPERATIONS"


class DeadlineStage(str, Enum):
    """Statutory stages across the dispute lifecycle."""

    OPEN_NEGOTIATION_INITIATION = "OPEN_NEGOTIATION_INITIATION"  # Window to submit notice via Portal
    OPEN_NEGOTIATION_RESPONSE = "OPEN_NEGOTIATION_RESPONSE"
    OPEN_NEGOTIATION_PERIOD = "OPEN_NEGOTIATION_PERIOD"          # 30-business-day negotiation period
    IDR_INITIATION = "IDR_INITIATION"                            # 4 business days post open negotiation
    ENTITY_SELECTION_NOTICE = "ENTITY_SELECTION_NOTICE"
    AGREEMENT_NOTICE = "AGREEMENT_NOTICE"
    AGREEMENT_PAYMENT = "AGREEMENT_PAYMENT"
    PAYMENT_DUE = "PAYMENT_DUE"
    ENTITY_FEE_REFUND = "ENTITY_FEE_REFUND"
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

    UNRESOLVED = "UNRESOLVED"
    NOT_APPLICABLE = "NOT_APPLICABLE"              # No prior determination exists
    ACTIVE_PROHIBITION = "ACTIVE_PROHIBITION"      # In statutory lockout; submission prohibited
    ELIGIBLE_FOR_SUBSEQUENT_IDR = "ELIGIBLE_FOR_SUBSEQUENT_IDR"  # Lockout expired, subsequent window open
    SUBSEQUENT_WINDOW_EXPIRED = "SUBSEQUENT_WINDOW_EXPIRED"      # Permitted subsequent window expired


class PriorDisputeReference(BaseModel):
    """Details regarding an earlier IDR determination for the same payer/service."""

    model_config = ConfigDict(frozen=True)

    prior_dispute_id: Optional[str] = None
    prior_determination_date: date
    prior_dispute_type: Optional[DisputeType] = None
    prior_open_negotiation_start_date: Optional[date] = None
    same_payer_party: Optional[bool] = None
    overlapping_service_code: Optional[bool] = None


class CoolingOffAssessment(BaseModel):
    """Comprehensive evaluation of the statutory cooling-off period."""

    model_config = ConfigDict(frozen=True)

    status: CoolingOffStatus
    prior_dispute_type: Optional[DisputeType] = None
    determination_date: Optional[date] = None
    prohibition_duration: int = 0
    prohibition_basis: CalculationBasis = CalculationBasis.CALENDAR_DAYS
    prohibition_end_date: Optional[date] = None
    rule_effective_date: Optional[date] = None
    rule_applicability_date: Optional[date] = None
    is_prohibited: bool = False
    subsequent_window_duration: int = 0
    subsequent_window_basis: CalculationBasis = CalculationBasis.BUSINESS_DAYS
    subsequent_window_end_date: Optional[date] = None
    business_days_remaining_in_window: Optional[int] = None
    statutory_citation: str = "45 CFR § 149.510(c)(4)(vi)"
    explanation: str
    evaluated_prior_dispute_count: int = 0
    prior_open_negotiation_start_date: Optional[date] = None
    prior_dispute_id: Optional[str] = None


class RegulatoryRule(BaseModel):
    """Statutory or regulatory rule specification under the Federal IDR framework."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    rule_name: str
    statutory_citation: str
    source_title: str
    source_url: str
    publication_date: date
    effective_date: date
    applicability_date: Optional[date] = None
    expiration_date: Optional[date] = None
    dispute_type: Optional[DisputeType] = None
    stage: DeadlineStage
    duration: int
    basis: CalculationBasis
    include_start_date: bool = False
    is_gateway_dependent: bool = False
    verification_status: Literal["VERIFIED", "PENDING_VERIFICATION"] = "VERIFIED"
    description: str
    version: str = "2026-11-20.1"
    correction_url: Optional[str] = None


class GatewayRegulatoryContext(BaseModel):
    """CMS Federal IDR Gateway operational capability and transition state.

    CMS bifurcated implementation:
    - November 13, 2026: Dispute forms (initiation, response, entity selection, offers)
      became available inside the Gateway. However, revised open negotiation functionality
      was NOT included.
    - Revised open-negotiation procedures through the Gateway become applicable strictly
      90 calendar days following the date CMS publishes an official notice of functionality
      availability. If unannounced, applicability is None.
    """

    model_config = ConfigDict(frozen=True)

    dispute_forms_operational: bool = False
    dispute_forms_operational_date: Optional[date] = None

    open_negotiation_portal_announced: bool = False
    open_negotiation_announcement_date: Optional[date] = None
    open_negotiation_transition_days: Literal[90] = 90


class RegulatoryAnnouncement(BaseModel):
    """Reviewed CMS source managed by the application release."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    source_id: str = Field(min_length=1)
    rule_id: Literal["RULE-ON-PERIOD-GATEWAY-2026"]
    capability_id: Literal["FEDERAL_IDR_OPEN_NEGOTIATION_PORTAL"]
    title: str = Field(min_length=1)
    source_url: str = Field(pattern=r"^https://(?:www\.)?(?:cms\.gov|govinfo\.gov|federalregister\.gov)/")
    document_identifier: str = Field(min_length=1)
    publication_date: date
    retrieved_date: date
    reviewed_date: date
    verification_status: Literal["VERIFIED", "PENDING_VERIFICATION"]
    reviewer_id: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    transition_days: Literal[90] = 90

    @property
    def applicability_date(self) -> Optional[date]:
        if not date(2026, 8, 3) <= self.publication_date <= date.max - timedelta(days=90):
            return None
        if not self.publication_date <= self.retrieved_date <= self.reviewed_date:
            return None
        return self.publication_date + timedelta(days=90)


class ReviewedDeadlineFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: UUID
    event_date: date
    document_id: UUID
    document_version: int = Field(ge=1)
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer_id: UUID
    source_reference: str
    scope_key: str


class BatchingTimingWindow(BaseModel):
    """Statutory timing constraints for batching claims under 45 CFR § 149.510(c)(3)."""

    model_config = ConfigDict(frozen=True)

    dispute_type: DisputeType
    status: str = "CALCULATED"
    service_window_business_days: Optional[int] = 30
    service_window_start: Optional[date] = None
    service_window_end: Optional[date] = None
    max_line_items: Optional[int] = 50
    statutory_citation: str = "45 CFR § 149.510(c)(3)"
    rule_id: Optional[str] = None
    applied_rule: Optional[RegulatoryRule] = None
    first_service_evidence: Optional[ReviewedDeadlineFact] = None
    negotiation_start_evidence: Optional[ReviewedDeadlineFact] = None
    description: str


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
    is_projected: bool = False
    window_start_date: Optional[date] = None
    override_evidence_ref: Optional[str] = None
    applied_rule: Optional[RegulatoryRule] = None
    regulatory_announcement: Optional[RegulatoryAnnouncement] = None
    trigger_evidence: Optional[ReviewedDeadlineFact] = None
    calculation_trace: Dict[str, Any] = Field(default_factory=dict)


class ApprovedDeadlineOverride(BaseModel):
    """Case-specific deadline or extension supplied by CMS, IDRE, or statutory relief."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    stage: DeadlineStage
    due_date: date
    evidence_ref: str = Field(min_length=1, max_length=256)
    relief_type: Optional[Literal[
        "CMS_GATEWAY_OUTAGE",
        "ADMINISTRATIVE_EXTENSION",
        "COURT_STAY",
        "EMERGENCY_DECLARATION",
        "INDIVIDUAL_IDRE_EXTENSION",
    ]] = "ADMINISTRATIVE_EXTENSION"
    approval_authority: Optional[str] = None
    approval_date: Optional[date] = None
    rationale: Optional[str] = None


class A06DeadlineRequest(BaseModel):
    """Request payload for evaluating dispute deadlines for a claim."""

    model_config = ConfigDict(extra="ignore")

    claim_id: UUID
    organization_id: UUID
    remittance_date: date  # Initial payment or notice of denial receipt date
    receipt_evidence_ref: Optional[str] = Field(default=None, min_length=1, max_length=256)
    dispute_type: DisputeType = DisputeType.SINGLE
    regulatory_rule_version: RegulatoryRuleVersion = RegulatoryRuleVersion.NSA_2026_OPERATIONS
    statutory_regime: str = "FEDERAL_NSA"  # FEDERAL_NSA or SPECIFIED_STATE_LAW
    state_of_service: Optional[str] = None
    dispute_id: Optional[UUID] = None
    first_service_date: Optional[date] = None
    open_negotiation_gateway_submission_date: Optional[date] = None
    # Portal event timestamps
    open_negotiation_notice_date: Optional[date] = None  # Date the open negotiation notice was first sent
    open_negotiation_end_date: Optional[date] = None
    idr_initiation_date: Optional[date] = None
    idr_entity_selection_date: Optional[date] = None
    offer_submitted_date: Optional[date] = None
    payment_determination_date: Optional[date] = None
    payment_date: Optional[date] = None
    agreement_reached_date: Optional[date] = None
    agreement_notice_date: Optional[date] = None
    dispute_withdrawn_date: Optional[date] = None
    # Prior dispute references for cooling-off evaluation
    prior_dispute: Optional[PriorDisputeReference] = None
    additional_prior_disputes: List[PriorDisputeReference] = Field(default_factory=list, max_length=100)
    # Evaluation reference date (defaults to current date if omitted)
    as_of_date: Optional[date] = None
    include_llm_narrative: bool = False
    approved_deadline_override: Optional[ApprovedDeadlineOverride] = None
    gateway_regulatory_context: Optional[GatewayRegulatoryContext] = None


class A06DeadlineOutput(BaseModel):
    """Handoff contract emitted by Agent A06: Deadline Intelligence."""

    model_config = ConfigDict(frozen=True)

    agent_id: str = "A06_DEADLINE_INTELLIGENCE"
    claim_id: UUID
    organization_id: UUID
    trigger_date: date
    receipt_evidence_ref: Optional[str] = None
    as_of_date: date
    statutory_regime: str
    state_of_service: Optional[str]
    dispute_type: DisputeType
    regulatory_rule_version: Optional[RegulatoryRuleVersion]
    current_dispute_stage: DeadlineStage
    milestones: List[DeadlineMilestone]
    cooling_off_assessment: CoolingOffAssessment
    next_deadline_name: Optional[str]
    next_deadline_date: Optional[date]
    business_days_to_next_deadline: Optional[int]
    overall_urgency: Optional[DeadlineUrgency]
    is_expired: bool
    holidays_observed_in_window: List[str]
    llm_enhanced: bool
    procedural_narrative: str
    recommended_actions: List[str]
    evaluated_at: datetime
    unresolved_reason: Optional[str] = None
    applicable_rule_ids: List[str] = Field(default_factory=list)
    batching_timing_window: Optional[BatchingTimingWindow] = None
    gateway_regulatory_context: Optional[GatewayRegulatoryContext] = None
    assessment_status: str = "CALCULATED"



class SavedDeadlineAssessment(BaseModel):
    assessment_id: UUID
    created_at: datetime
    result: A06DeadlineOutput



class ReviewedPriorDispute(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    prior_dispute_id: str = Field(min_length=1, max_length=256)
    prior_dispute_type: DisputeType
    same_payer_party: bool
    overlapping_service_code: bool


class DeadlineEvidenceEvent(BaseModel):
    """Human attestation backed by a claim-linked evidence document version."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_type: Literal[
        "INITIAL_PAYMENT_RECEIVED",
        "DENIAL_NOTICE_RECEIVED",
        "OPEN_NEGOTIATION_NOTICE_SENT",
        "OPEN_NEGOTIATION_GATEWAY_SUBMITTED",
        "OPEN_NEGOTIATION_CLOSED",
        "FIRST_SERVICE_FURNISHED",
        "PRIOR_OPEN_NEGOTIATION_STARTED",
        "PRIOR_PAYMENT_DETERMINATION_ISSUED",
        "IDR_INITIATION_SUBMITTED",
        "ENTITY_SELECTION_RESPONSE_FILED",
        "IDR_ENTITY_SELECTED",
        "DEFAULT_ENTITY_ASSIGNED",
        "OFFER_SUBMITTED",
        "PAYMENT_DETERMINATION_ISSUED",
        "PAYMENT_COMPLETED",
        "DISPUTE_WITHDRAWN",
        "DISPUTE_SETTLED",
        "OFFICIAL_RELIEF_GRANTED",
    ]
    event_date: date
    dispute_id: Optional[UUID] = None
    document_id: UUID
    document_version: int = Field(ge=1)
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_reference: str = Field(min_length=1, max_length=256)
    prior_dispute_facts: Optional[ReviewedPriorDispute] = None
    relief_facts: Optional[ApprovedDeadlineOverride] = None
