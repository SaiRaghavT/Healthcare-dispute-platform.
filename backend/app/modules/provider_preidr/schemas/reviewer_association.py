"""Pydantic contracts for A02 remittance reviewer association workflow.

Enforces strict provenance, explicit reviewer identity, tenant isolation,
and separation of reviewer approval from semantic verification and canonical evidence.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


class ReviewerAssociationModel(BaseModel):
    """Immutable base model rejecting unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


AssociationType = Literal["PAYER", "PROVIDER", "CLP", "SVC"]
ReviewDecision = Literal["APPROVED", "REJECTED"]
ProposalStatus = Literal["PENDING", "APPROVED", "REJECTED"]


class TargetCandidate(ReviewerAssociationModel):
    """A potential candidate target presented for reviewer selection."""

    target_id: str = Field(min_length=1)
    target_type: str = Field(min_length=1)
    display_name: str | None = None
    identifier: str | None = None
    confidence: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    match_reasons: tuple[str, ...] = ()


class AssociationProposal(ReviewerAssociationModel):
    """A reviewable association proposal across party, claim, or line levels."""

    proposal_id: UUID
    artifact_id: UUID
    batch_id: UUID | None = None
    adjudication_record_id: UUID | None = None
    association_type: AssociationType
    status: ProposalStatus = "PENDING"
    transaction_control_number: str | None = None
    source_segment_ordinal: int = Field(ge=1)
    raw_identifier: str | None = None
    raw_identifier_qualifier: str | None = None
    raw_name: str | None = None
    adjudication_id: str | None = None
    payer_claim_control_number: str | None = None
    provider_claim_identifier: str | None = None
    patient_control_number: str | None = None
    service_ordinal: int | None = None
    procedure_code: str | None = None
    total_charge_amount: Decimal | None = None
    payment_amount: Decimal | None = None
    patient_responsibility_amount: Decimal | None = None
    candidates: tuple[TargetCandidate, ...] = ()
    reason: str = Field(min_length=1)
    mapping_status: Literal["UNVERIFIED"] = "UNVERIFIED"
    canonical_evidence_eligible: Literal[False] = False


class AssociationDecisionSubmission(ReviewerAssociationModel):
    """Reviewer decision payload submitted by an authorized human reviewer."""

    proposal_id: UUID
    artifact_id: UUID
    association_type: AssociationType
    decision: ReviewDecision
    target_id: str | None = None
    target_type: str | None = None
    raw_identifier_qualifier: str | None = None
    raw_identifier: str | None = None
    adjudication_id: str | None = None
    service_ordinal: int | None = None
    notes: str | None = Field(default=None, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def validate_decision_shape(self) -> AssociationDecisionSubmission:
        if self.decision == "APPROVED":
            if not self.target_id or not self.target_id.strip():
                raise ValueError("APPROVED decision requires a non-empty target_id.")
        elif self.decision == "REJECTED":
            if self.target_id is not None:
                raise ValueError("REJECTED decision must not specify a target_id.")
        return self


class AssociationDecisionRecordResponse(ReviewerAssociationModel):
    """Persisted reviewer association decision with full provenance."""

    decision_id: UUID
    proposal_id: UUID
    artifact_id: UUID
    batch_id: UUID | None = None
    adjudication_record_id: UUID | None = None
    association_type: AssociationType
    decision: ReviewDecision
    status: Literal["APPROVED", "REJECTED"]
    reviewer_id: UUID
    reviewer_email: str
    tenant_provider_organization_id: UUID
    decided_at: datetime
    target_id: str | None = None
    target_type: str | None = None
    notes: str | None = None
    idempotency_key: str | None = None
    source_provenance: dict
    original_proposal: dict
    canonical_evidence_created: Literal[False] = False
    semantic_verification_status: Literal["UNVERIFIED"] = "UNVERIFIED"

    @field_validator("decided_at")
    @classmethod
    def timestamps_are_aware(cls, value: datetime) -> datetime:
        return _aware_utc(value)


class PendingProposalsListResponse(ReviewerAssociationModel):
    """Paginated list of association proposals requiring reviewer action."""

    items: tuple[AssociationProposal, ...]
    total: int = Field(ge=0)
    artifact_id: UUID | None = None
    provider_organization_id: UUID
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)


class DecisionListResponse(ReviewerAssociationModel):
    """List of persisted reviewer association decisions for audit/traceability."""

    items: tuple[AssociationDecisionRecordResponse, ...]
    total: int = Field(ge=0)
    provider_organization_id: UUID
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)


class CanonicalRemittanceIntegrationRequest(ReviewerAssociationModel):
    """Request payload to integrate reviewed and verified 835 into canonical evidence."""

    specification_version: str = Field(
        ...,
        description="Approved 005010X221A1 semantic specification version, e.g. x12-835-005010X221A1-verified-v1",
    )
    lineage_overrides: dict[str, dict] | None = None


class IntegratedAdjudicationItem(ReviewerAssociationModel):
    adjudication_record_id: UUID
    adjudication_id: str
    target_source_type: str
    target_claim_id: UUID
    match_decision_id: UUID
    payer_paid_amount: Decimal
    service_line_count: int
    payer_reported_allowed_amount: Decimal | None = None


class CanonicalRemittanceIntegrationResponse(ReviewerAssociationModel):
    """Result of safely integrating semantically verified 835 into canonical evidence."""

    batch_id: UUID
    artifact_id: UUID
    idempotency_key: str
    status: Literal["INTEGRATED", "DUPLICATE"]
    is_verified: bool
    semantic_specification_version: str
    adjudications: tuple[IntegratedAdjudicationItem, ...]
    message: str

