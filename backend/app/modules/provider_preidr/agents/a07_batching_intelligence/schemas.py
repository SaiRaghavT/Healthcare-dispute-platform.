"""Pydantic v2 schemas for Agent A07 — Batching Intelligence.

Defines input claims, line items, LLM candidate proposal envelopes,
deterministic validation results, and final batch assessments.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, ConfigDict
from uuid import UUID


class BatchingRuleVersion(str, Enum):
    CMS_2026_UPDATED = "CMS_2026_UPDATED"  # Open negotiation >= 2026-11-01 (50 lines, 3 pathways, 30d window)
    CMS_HISTORICAL_PRE_NOV_2026 = "CMS_HISTORICAL_PRE_NOV_2026"  # Open negotiation < 2026-11-01
    UNRESOLVED = "UNRESOLVED"


class SimilarityPathway(str, Enum):
    SINGLE_PATIENT_ENCOUNTER = "SINGLE_PATIENT_ENCOUNTER"  # Pathway A
    SAME_OR_COMPARABLE_SERVICE_CODE = "SAME_OR_COMPARABLE_SERVICE_CODE"  # Pathway B
    SPECIALTY_SPECIFIC_CPT_RANGE = "SPECIALTY_SPECIFIC_CPT_RANGE"  # Pathway C
    UNRESOLVED = "UNRESOLVED"
    INELIGIBLE = "INELIGIBLE"


class SpecialtyCodeFamily(str, Enum):
    ANESTHESIOLOGY = "ANESTHESIOLOGY"
    RADIOLOGY_DIAGNOSTIC = "RADIOLOGY_DIAGNOSTIC"
    RADIOLOGY_ULTRASOUND = "RADIOLOGY_ULTRASOUND"
    RADIOLOGY_GUIDANCE = "RADIOLOGY_GUIDANCE"
    RADIOLOGY_BREAST = "RADIOLOGY_BREAST"
    RADIOLOGY_BONE_JOINT = "RADIOLOGY_BONE_JOINT"
    RADIOLOGY_RADIATION_ONCOLOGY = "RADIOLOGY_RADIATION_ONCOLOGY"
    RADIOLOGY_NUCLEAR_MEDICINE = "RADIOLOGY_NUCLEAR_MEDICINE"
    PATHOLOGY_PANELS = "PATHOLOGY_PANELS"
    PATHOLOGY_DRUG_TESTING = "PATHOLOGY_DRUG_TESTING"
    PATHOLOGY_ASSAYS = "PATHOLOGY_ASSAYS"
    PATHOLOGY_URINALYSIS = "PATHOLOGY_URINALYSIS"
    PATHOLOGY_MOLECULAR = "PATHOLOGY_MOLECULAR"
    PATHOLOGY_GENOMIC = "PATHOLOGY_GENOMIC"
    PATHOLOGY_CHEMISTRY = "PATHOLOGY_CHEMISTRY"
    PATHOLOGY_HEMATOLOGY = "PATHOLOGY_HEMATOLOGY"
    PATHOLOGY_IMMUNOLOGY = "PATHOLOGY_IMMUNOLOGY"
    PATHOLOGY_TRANSFUSION = "PATHOLOGY_TRANSFUSION"
    PATHOLOGY_MICROBIOLOGY = "PATHOLOGY_MICROBIOLOGY"
    PATHOLOGY_ANATOMIC = "PATHOLOGY_ANATOMIC"
    NONE = "NONE"


class BatchingEligibilityStatus(str, Enum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    UNRESOLVED = "UNRESOLVED"
    BLOCKED = "BLOCKED"
    PENDING_REVIEW = "PENDING_REVIEW"


class HumanReviewStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REGENERATION_REQUESTED = "REGENERATION_REQUESTED"


class BatchCandidateClaimLine(BaseModel):
    line_id: str
    claim_id: str
    line_number: int
    service_code: str
    code_system: str = "CPT"
    service_description: str = ""
    service_date: date
    billed_amount: Optional[Decimal] = None
    modifiers: List[str] = Field(default_factory=list)
    is_anesthesia_qualifying_circumstance: bool = False
    is_traditional_add_on: bool = False
    primary_service_code: Optional[str] = None


class BatchCandidateClaim(BaseModel):
    claim_id: str
    dispute_id: Optional[str] = None
    provider_npi: str
    provider_tin: Optional[str] = None
    facility_id: Optional[str] = None
    payer_id: str
    plan_id: Optional[str] = None
    plan_type: Optional[str] = None  # e.g., "SELF_INSURED" or "FULLY_INSURED"
    tpa_id: Optional[str] = None
    patient_id: str  # Pseudonymous patient reference
    encounter_id: Optional[str] = None
    claim_form_id: Optional[str] = None
    open_negotiation_start_date: Optional[date] = None
    open_negotiation_end_date: Optional[date] = None
    a06_assessment_id: Optional[str] = None
    prior_dispute_id: Optional[str] = None
    prior_dispute_type: Optional[str] = None  # "BATCHED", "SINGLE", "BUNDLED"
    prior_determination_date: Optional[date] = None
    prior_open_negotiation_start_date: Optional[date] = None
    cooling_off_start_date: Optional[date] = None
    cooling_off_end_date: Optional[date] = None
    is_cooling_off_active: Optional[bool] = None
    cooling_off_statutory_basis: Optional[str] = None  # "30_BUSINESS_DAYS" or "90_CALENDAR_DAYS"
    cooling_off_rule_id: Optional[str] = None
    is_bundled_payment_arrangement: bool = False
    is_idr_eligible: Optional[bool] = None
    eligibility_status: Optional[str] = None  # "ELIGIBLE", "INELIGIBLE", "UNASSESSED"
    statutory_regime: Optional[str] = None
    ineligibility_reason: Optional[str] = None
    lines: List[BatchCandidateClaimLine] = Field(default_factory=list)


class ProposedGroupCandidate(BaseModel):
    candidate_group_id: str
    claim_ids: List[str] = Field(default_factory=list)
    line_ids: List[str] = Field(default_factory=list)
    proposed_similarity_pathway: SimilarityPathway = SimilarityPathway.UNRESOLVED
    candidate_code_relationships: List[str] = Field(default_factory=list)
    supporting_facts: List[str] = Field(default_factory=list)
    missing_facts: List[str] = Field(default_factory=list)
    potential_conflicts: List[str] = Field(default_factory=list)
    explanation: str = ""


class OllamaBatchProposalResponse(BaseModel):
    proposed_groups: List[ProposedGroupCandidate] = Field(default_factory=list)
    unassigned_claim_ids: List[str] = Field(default_factory=list)
    review_required_items: List[str] = Field(default_factory=list)


class ValidationCheckResult(BaseModel):
    check_name: str
    passed: bool
    details: str
    statutory_citation: Optional[str] = None
    is_unresolved: bool = False


class ProposedBatch(BaseModel):
    proposed_batch_id: str
    group_index: int
    claim_ids: List[str] = Field(default_factory=list)
    line_item_ids: List[str] = Field(default_factory=list)
    qualified_line_item_count: int
    provider_npi: str
    payer_id: str
    plan_id: Optional[str] = None
    similarity_pathway: SimilarityPathway
    specialty_family: Optional[SpecialtyCodeFamily] = None
    earliest_service_date: date
    latest_service_date: date
    service_date_interval_business_days: int
    open_negotiation_start_date: Optional[date] = None
    open_negotiation_end_date: Optional[date] = None
    status: BatchingEligibilityStatus
    governing_rule_id: str
    rule_version: str
    validation_checks: List[ValidationCheckResult] = Field(default_factory=list)
    failed_criteria: List[str] = Field(default_factory=list)
    unresolved_criteria: List[str] = Field(default_factory=list)
    ai_explanation: Optional[str] = None
    human_review_status: HumanReviewStatus = HumanReviewStatus.PENDING
    reviewer_notes: Optional[str] = None


class IncompatibleClaim(BaseModel):
    claim_id: str
    reason: str
    statutory_violation: str


class UnresolvedClaim(BaseModel):
    claim_id: str
    status: str = "UNASSESSED"
    reason: str
    required_action: Optional[str] = None


class PersistedCandidateSelection(BaseModel):
    """Identifiers are selectors and never confer access to a record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    canonical_claim_id: UUID
    a05_determination_id: UUID | None = None
    a06_assessment_id: UUID | None = None


class PersistedBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[PersistedCandidateSelection] = Field(min_length=2, max_length=100)


class BatchMemberLine(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    intake_line_id: UUID
    line_number: int = Field(ge=1)


class BatchCandidateEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    canonical_claim_id: UUID
    claim_version: int = Field(ge=1)
    source_payload_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    a05_determination_id: UUID
    a05_input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    a06_assessment_id: UUID
    a06_input_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    a06_as_of_date: date
    a06_dispute_id: UUID | None = None
    candidate_facts_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    member_lines: tuple[BatchMemberLine, ...]


class BatchAssessmentResult(BaseModel):
    assessment_id: str
    input_hash: Optional[str] = None
    tenant_id: str
    generation_run_id: str
    created_at: datetime
    governing_framework: BatchingRuleVersion
    total_claims_evaluated: int
    total_lines_evaluated: int
    proposed_batches: List[ProposedBatch] = Field(default_factory=list)
    incompatible_claims: List[IncompatibleClaim] = Field(default_factory=list)
    unresolved_claims: List[UnresolvedClaim] = Field(default_factory=list)
    candidate_selections: tuple[PersistedCandidateSelection, ...] = ()
    candidate_evidence: tuple[BatchCandidateEvidence, ...] = ()
    unassigned_line_items: List[str] = Field(default_factory=list)
    llm_metadata: Dict[str, Any] = Field(default_factory=dict)
    calculation_trace: List[str] = Field(default_factory=list)
    human_review_status: HumanReviewStatus = HumanReviewStatus.PENDING
    reviewer_decision: Optional[HumanReviewStatus] = None
    reviewer_notes: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    reviewed_by: Optional[str] = None


class BatchGenerationRequest(BaseModel):
    tenant_id: str
    claims: List[BatchCandidateClaim] = Field(default_factory=list)
    claim_ids: Optional[List[str]] = None
    as_of_date: Optional[date] = None
    use_llm_assist: bool = True
    split_oversized: bool = True


class BatchReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_decision: HumanReviewStatus
    reviewer_notes: Optional[str] = None
