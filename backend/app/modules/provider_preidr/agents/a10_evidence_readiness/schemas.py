
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ============================================================
# BASE SCHEMA
# ============================================================

class EvidenceReadinessBaseSchema(BaseModel):
    """Base contract for A10 Evidence Readiness schemas."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )


# ============================================================
# ENUMS
# ============================================================

class EvidenceReadinessStatus(str, Enum):
    READY = "READY"
    PARTIALLY_READY = "PARTIALLY_READY"
    NOT_READY = "NOT_READY"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class EvidenceStage(str, Enum):
    INITIATION = "INITIATION"
    ENTITY_SELECTION = "ENTITY_SELECTION"
    OFFER_SUBMISSION = "OFFER_SUBMISSION"
    GENERAL = "GENERAL"


class EvidenceCategory(str, Enum):
    CLAIM = "CLAIM"
    PAYMENT = "PAYMENT"
    CONTRACT = "CONTRACT"
    CLINICAL = "CLINICAL"
    PROVIDER_CREDENTIALS = "PROVIDER_CREDENTIALS"
    FACILITY_INFORMATION = "FACILITY_INFORMATION"
    MARKET_INFORMATION = "MARKET_INFORMATION"
    NETWORK_NEGOTIATION = "NETWORK_NEGOTIATION"
    QPA = "QPA"
    OPEN_NEGOTIATION = "OPEN_NEGOTIATION"
    IDR_INITIATION = "IDR_INITIATION"
    ENTITY_SELECTION = "ENTITY_SELECTION"
    OFFER = "OFFER"
    CORRESPONDENCE = "CORRESPONDENCE"
    OTHER = "OTHER"


class EvidenceRequirementStatus(str, Enum):
    SATISFIED = "SATISFIED"
    MISSING = "MISSING"
    INCOMPLETE = "INCOMPLETE"
    UNREADABLE = "UNREADABLE"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class EvidenceReviewDecisionStatus(str, Enum):
    SATISFIED = "SATISFIED"
    MISSING = "MISSING"
    INCOMPLETE = "INCOMPLETE"
    UNREADABLE = "UNREADABLE"


class DocumentProcessingStatus(str, Enum):
    NOT_PROCESSED = "NOT_PROCESSED"
    PROCESSING = "PROCESSING"
    PARTIAL = "PARTIAL"
    PROCESSED = "PROCESSED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class EvidenceSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


# ============================================================
# SOURCE REFERENCES
# ============================================================

class EvidenceSourceReference(EvidenceReadinessBaseSchema):
    """
    Traceable reference to evidence extracted by A09.

    A10 must preserve source document and location references.
    It must not invent page or chunk references.
    """

    document_id: UUID
    page_number: int | None = Field(default=None, ge=1)
    chunk_id: str | None = None
    chunk_index: int | None = Field(default=None, ge=0)

    source_text: str | None = None
    relevance_score: float | None = Field(default=None, ge=0, le=1)


# ============================================================
# DOCUMENT INPUT
# ============================================================

class EvidenceDocumentInput(EvidenceReadinessBaseSchema):
    """
    Read-only document information retrieved from A08/A09.

    This is an internal service contract, not an upload request.
    """

    document_id: UUID
    dispute_id: UUID | None = None

    file_name: str | None = None
    mime_type: str | None = None
    document_type: str | None = None

    processing_status: DocumentProcessingStatus = (
        DocumentProcessingStatus.UNKNOWN
    )

    extracted_metadata: dict[str, Any] = Field(default_factory=dict)
    available_categories: list[EvidenceCategory] = Field(
        default_factory=list
    )

    created_at: datetime | None = None


# ============================================================
# REQUEST
# ============================================================

class EvidenceReadinessRequest(EvidenceReadinessBaseSchema):
    """Request to evaluate evidence associated with a dispute."""

    dispute_id: UUID

    stage: EvidenceStage = EvidenceStage.GENERAL

    # Optional dispute context used to select applicable checklist rules.
    dispute_type: str | None = Field(default=None, max_length=100)

    # Optional context for rule selection; not an IDR eligibility decision.
    service_type: str | None = Field(default=None, max_length=100)

    include_optional_requirements: bool = True


class EvidenceRequirementReview(EvidenceReadinessBaseSchema):
    """Human decision for a candidate evidence requirement."""

    requirement_code: str = Field(min_length=1, max_length=100)
    decision: EvidenceReviewDecisionStatus
    source_references: list[EvidenceSourceReference] = Field(default_factory=list)
    review_notes: str | None = Field(default=None, max_length=2000)


class EvidenceReadinessReviewRecord(EvidenceReadinessBaseSchema):
    """Persisted A10 reviewer decision returned from review history."""

    review_id: UUID
    assessment_id: UUID
    organization_id: UUID
    dispute_id: UUID
    reviewer_user_id: UUID
    stage: EvidenceStage
    checklist_version: str
    requirement_code: str
    automated_status: EvidenceRequirementStatus
    decision: EvidenceReviewDecisionStatus
    source_references: list[EvidenceSourceReference] = Field(default_factory=list)
    review_notes: str | None = None
    reviewed_at: datetime


class EvidenceReadinessReviewHistory(EvidenceReadinessBaseSchema):
    assessment_id: UUID
    reviews: list[EvidenceReadinessReviewRecord] = Field(default_factory=list)


class EvidenceReadinessReviewRequest(EvidenceReadinessBaseSchema):
    """Assessment inputs and reviewer decisions for A10 candidates."""

    assessment_request: EvidenceReadinessRequest
    decisions: list[EvidenceRequirementReview] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_unique_decisions(self):
        codes = [decision.requirement_code for decision in self.decisions]
        if len(codes) != len(set(codes)):
            raise ValueError("Each requirement can be reviewed only once per request.")
        return self


class ClaimEvidenceReadinessReviewRequest(EvidenceReadinessBaseSchema):
    """Claim-scoped reviewer decisions for A10 candidates."""

    stage: EvidenceStage = EvidenceStage.INITIATION
    service_type: str | None = None
    include_optional: bool = True
    decisions: list[EvidenceRequirementReview] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_unique_decisions(self):
        codes = [decision.requirement_code for decision in self.decisions]
        if len(codes) != len(set(codes)):
            raise ValueError("Each requirement can be reviewed only once per request.")
        return self


# ============================================================
# CHECKLIST REQUIREMENT
# ============================================================

class EvidenceChecklistRequirement(EvidenceReadinessBaseSchema):
    """One evidence requirement from a versioned checklist."""

    requirement_code: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    description: str

    category: EvidenceCategory
    stage: EvidenceStage

    is_mandatory: bool = False

    # False means the requirement is advisory, not a readiness blocker.
    blocks_readiness: bool = False

    applicable: bool = True
    applicability_reason: str | None = None

    # Source traceability for the checklist rule.
    source_document: str | None = None
    source_section: str | None = None
    source_page: int | None = Field(default=None, ge=1)

    cms_source_title: str | None = None
    cms_source_version: str | None = None
    cms_source_url: str | None = None
    cms_source_section: str | None = None
    cms_source_page: int | None = Field(default=None, ge=1)

    checklist_version: str = "1.0"


# ============================================================
# EVIDENCE FINDINGS
# ============================================================

class EvidenceRequirementFinding(EvidenceReadinessBaseSchema):
    """Evaluation result for one checklist requirement."""

    requirement_code: str
    title: str
    category: EvidenceCategory

    status: EvidenceRequirementStatus
    automated_status: EvidenceRequirementStatus | None = None
    severity: EvidenceSeverity = EvidenceSeverity.MEDIUM

    is_mandatory: bool = False
    blocks_readiness: bool = False

    explanation: str

    matched_documents: list[EvidenceSourceReference] = Field(
        default_factory=list
    )
    reviewed_source_references: list[EvidenceSourceReference] = Field(
        default_factory=list
    )

    recommended_action: str | None = None
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    review_notes: str | None = None

    source_document: str | None = None
    source_section: str | None = None
    source_page: int | None = Field(default=None, ge=1)

    cms_source_title: str | None = None
    cms_source_version: str | None = None
    cms_source_url: str | None = None
    cms_source_section: str | None = None
    cms_source_page: int | None = Field(default=None, ge=1)


# ============================================================
# DOCUMENT PROCESSING FINDINGS
# ============================================================

class DocumentProcessingFinding(EvidenceReadinessBaseSchema):
    """Processing issue affecting evidence availability."""

    document_id: UUID
    file_name: str | None = None

    processing_status: DocumentProcessingStatus
    processing_warnings: list[str] = Field(default_factory=list)
    explanation: str

    requires_action: bool = True


# ============================================================
# RESPONSE
# ============================================================

class EvidenceReadinessResponse(EvidenceReadinessBaseSchema):
    """Complete A10 evidence readiness assessment."""

    assessment_id: UUID
    dispute_id: UUID

    stage: EvidenceStage
    dispute_type: str | None = None

    readiness_status: EvidenceReadinessStatus

    total_requirements: int = Field(ge=0)
    satisfied_requirements: int = Field(ge=0)
    missing_requirements: int = Field(ge=0)
    incomplete_requirements: int = Field(ge=0)
    review_required_count: int = Field(ge=0)

    findings: list[EvidenceRequirementFinding] = Field(
        default_factory=list
    )

    document_processing_findings: list[
        DocumentProcessingFinding
    ] = Field(default_factory=list)

    evaluated_document_ids: list[UUID] = Field(
        default_factory=list
    )

    checklist_version: str = "1.0"

    assessed_at: datetime

    limitations: list[str] = Field(default_factory=list)
