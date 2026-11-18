"""Typed A01 human approval API contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.schemas.api import ClaimIntakeDetailResponse


ApprovalDecision = Literal["APPROVED", "REJECTED", "RETURNED_FOR_CORRECTION"]


class ClaimApprovalDecisionRequest(BaseModel):
    decision: ApprovalDecision
    comments: str | None = Field(default=None, max_length=2000)
    dispute_id: UUID | None = None


class ClaimApprovalHistoryEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    approval_id: UUID
    intake_id: UUID
    canonical_dispute_claim_id: UUID | None
    canonical_dispute_id: UUID | None
    provider_organization_id: UUID
    approver_user_id: UUID
    decision: ApprovalDecision
    decision_at: datetime
    comments: str | None
    audit_metadata: dict


class ClaimApprovalQueueResponse(BaseModel):
    items: list[ClaimIntakeDetailResponse]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ClaimApprovalReviewResponse(BaseModel):
    intake: ClaimIntakeDetailResponse
    history: list[ClaimApprovalHistoryEntry]


class ClaimApprovalDecisionResponse(BaseModel):
    intake_id: UUID
    intake_status: str
    decision: ClaimApprovalHistoryEntry
