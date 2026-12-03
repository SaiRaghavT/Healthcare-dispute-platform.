"""Authenticated PY-16 Stage 5A API request/response contracts. Client metadata never grants policy or trust."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

from .agents.py12_financial_exposure.integration_schemas import CanonicalClaimSelection
from .agents.py16_idr_readiness.queue_schemas import PY16QueueAction, PY16QueueState, PY16QueueType
from .agents.py16_idr_readiness.review_schemas import (
    PY16BlockerState,
    PY16ReviewAction,
    PY16ReviewDisposition,
    PY16ReviewState,
)
from .agents.py16_idr_readiness.schemas import ReadinessStatus

Digest = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[StrictStr, Field(min_length=1, max_length=256)]
Rationale = Annotated[StrictStr, Field(min_length=1, max_length=4000)]

PY16_ROLE_PERMISSIONS = {
    "GRANT_ADMIN": frozenset({"grant.manage", "audit.read"}),
    "ASSESSOR": frozenset(
        {
            "assessment.execute",
            "assessment.read",
            "findings.read",
            "action.record",
            "reassessment.request",
            "history.read",
            "queue.read",
            "handoff.prepare",
        }
    ),
    "REVIEWER": frozenset(
        {
            "assessment.read",
            "findings.read",
            "review.create",
            "review.transition",
            "review.complete",
            "action.record",
            "reassessment.request",
            "history.read",
            "queue.read",
            "queue.manage",
        }
    ),
    "SUPERVISOR": frozenset(
        {
            "assessment.execute",
            "assessment.read",
            "findings.read",
            "review.create",
            "review.transition",
            "review.complete",
            "action.record",
            "reassessment.request",
            "history.read",
            "queue.read",
            "queue.manage",
            "handoff.prepare",
            "audit.read",
        }
    ),
}


class PY16APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class CreateReadinessAssessmentBody(PY16APIModel):
    claims: tuple[CanonicalClaimSelection, ...] = Field(min_length=1, max_length=100)
    negotiation_cycle_id: Identifier
    correlation_id: Identifier
    evidence_references: tuple[Identifier, ...] = Field(default=(), max_length=200)
    expected_head_revision: StrictInt = Field(default=0, ge=0)
    expected_head_digest: Digest | None = None

    @model_validator(mode="after")
    def validate_scope_and_cas(self):
        if len({c.claim_id for c in self.claims}) != len(self.claims):
            raise ValueError("duplicate claim selection")
        lines = [line_id for c in self.claims for line_id in c.line_ids]
        if len(set(lines)) != len(lines):
            raise ValueError("duplicate line selection")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        if (self.expected_head_revision == 0) != (self.expected_head_digest is None):
            raise ValueError("paired assessment CAS revision and digest required")
        return self


class CreateReviewPackageBody(PY16APIModel):
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest


class CreateQueueEntryBody(PY16APIModel):
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest


class TransitionReviewBody(PY16APIModel):
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    action: PY16ReviewAction
    disposition: PY16ReviewDisposition | None = None
    rationale: Rationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique_evidence(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        return self


class RecordCorrectiveActionBody(PY16APIModel):
    blocker_id: UUID
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    target_status: PY16BlockerState
    action_summary: Rationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)
    requires_reassessment: bool = True

    @model_validator(mode="after")
    def unique_evidence(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        return self


class RequestReassessmentBody(PY16APIModel):
    prior_assessment_id: UUID
    prior_assessment_revision: StrictInt = Field(ge=1)
    prior_assessment_digest: Digest
    expected_head_revision: StrictInt = Field(ge=1)
    expected_head_digest: Digest
    corrective_action_ids: tuple[UUID, ...] = Field(default=(), max_length=100)
    trigger_reason: Rationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique_refs(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        if len(set(self.corrective_action_ids)) != len(self.corrective_action_ids):
            raise ValueError("duplicate corrective_action_ids")
        return self


class QueueTransitionBody(PY16APIModel):
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    action: PY16QueueAction
    target_assignee_reference: Identifier | None = None
    rationale: Rationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_queue_command(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        if self.action in {PY16QueueAction.ASSIGN, PY16QueueAction.REASSIGN} and not self.target_assignee_reference:
            raise ValueError(f"{self.action.value} requires target_assignee_reference")
        return self


class PrepareDownstreamHandoffBody(PY16APIModel):
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    review_id: UUID
    review_package_digest: Digest
    expected_head_revision: StrictInt = Field(ge=1)
    expected_head_digest: Digest
    rationale: Rationale


class ReadinessAssessmentSummaryResponse(PY16APIModel):
    assessment_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope_key: Digest
    revision: StrictInt
    assessment_digest: Digest
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    overall_status: ReadinessStatus
    handling_tier: StrictStr | None = None
    reassessment_pending: bool = False
    is_submission_authorization: Literal[False] = False
    created_at: AwareDatetime


class ReadinessFindingsResponse(PY16APIModel):
    assessment_id: UUID
    dispute_id: UUID
    assessment_digest: Digest
    blocker_count: StrictInt
    blockers: tuple[dict, ...]
    corrective_actions: tuple[dict, ...]
    is_submission_authorization: Literal[False] = False


class ReadinessQueueResponse(PY16APIModel):
    queue_entry_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    queue_type: PY16QueueType
    queue_state: PY16QueueState
    assigned_to_reference: Identifier | None = None
    revision: StrictInt
    package_digest: Digest
    is_submission_authorization: Literal[False] = False


class ReadinessReviewResponse(PY16APIModel):
    review_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    assessment_revision: StrictInt
    assessment_digest: Digest
    state: PY16ReviewState
    disposition: PY16ReviewDisposition | None = None
    revision: StrictInt
    package_digest: Digest
    is_submission_authorization: Literal[False] = False


class ReadinessHandoffResponse(PY16APIModel):
    handoff_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    assessment_revision: StrictInt
    assessment_digest: Digest
    review_id: UUID
    review_package_digest: Digest
    status: Literal["PREPARED", "INVALIDATED_BY_REASSESSMENT"]
    handoff_digest: Digest
    is_submission_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False
    prepared_at: AwareDatetime


class ReadinessHistoryResponse(PY16APIModel):
    dispute_id: UUID
    scope_key: Digest
    assessments: tuple[ReadinessAssessmentSummaryResponse, ...]
    reassessments: tuple[dict, ...]
    handoffs: tuple[ReadinessHandoffResponse, ...]


class ReadinessAuditEventView(PY16APIModel):
    id: UUID
    dispute_id: UUID
    scope_key: Digest
    subject: Identifier
    operation: Identifier
    resource_id: UUID
    created_at: AwareDatetime
    digest: Digest
