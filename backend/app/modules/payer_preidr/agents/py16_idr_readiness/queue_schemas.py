"""Immutable PY-16 readiness escalation queue and single-assignee operational routing contracts."""
from __future__ import annotations

from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    FrozenGovernanceModel,
    snapshot_digest,
)
from ..py08_deadline_compliance.governance_schemas import aware
from ..py13_dispute_triage.governance_schemas import HandlingTier
from .review_schemas import Digest, ReadinessIdentifier, ReadinessRationale
from .schemas import ReadinessStatus

MAX_QUEUE_HISTORY_REVISIONS = 1000
MAX_QUEUE_PACKAGE_BYTES = 1_000_000


class PY16QueueType(StrEnum):
    STANDARD = "STANDARD"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    ESCALATION = "ESCALATION"
    REASSESSMENT = "REASSESSMENT"


class PY16QueueState(StrEnum):
    UNASSIGNED = "UNASSIGNED"
    ASSIGNED = "ASSIGNED"
    ESCALATED = "ESCALATED"
    IN_REVIEW = "IN_REVIEW"
    REASSESSMENT_REQUIRED = "REASSESSMENT_REQUIRED"
    COMPLETED = "COMPLETED"
    CLOSED = "CLOSED"


class PY16QueueAction(StrEnum):
    ASSIGN = "ASSIGN"
    REASSIGN = "REASSIGN"
    ESCALATE = "ESCALATE"
    START_REVIEW = "START_REVIEW"
    REQUEST_REASSESSMENT = "REQUEST_REASSESSMENT"
    COMPLETE = "COMPLETE"
    CLOSE = "CLOSE"


class PY16QueueEvent(FrozenGovernanceModel):
    revision: StrictInt = Field(ge=1)
    actor_reference: ReadinessIdentifier
    occurred_at: AwareDatetime
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_digest: Digest
    action: PY16QueueAction
    target_queue_type: PY16QueueType
    target_state: PY16QueueState
    previous_assignee_reference: ReadinessIdentifier | None = None
    target_assignee_reference: ReadinessIdentifier | None = None
    rationale: ReadinessRationale
    evidence_references: tuple[ReadinessIdentifier, ...] = Field(min_length=1, max_length=200)

    _occurred = field_validator("occurred_at")(aware)

    @model_validator(mode="after")
    def valid_queue_event(self):
        if self.revision != self.expected_revision + 1:
            raise ValueError("queue event revision must increment expected_revision by 1")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in queue event")
        if self.action == PY16QueueAction.ASSIGN:
            if self.previous_assignee_reference is not None or self.target_assignee_reference is None:
                raise ValueError("ASSIGN requires no active assignee and explicit target_assignee_reference")
        elif self.action == PY16QueueAction.REASSIGN:
            if (
                self.previous_assignee_reference is None
                or self.target_assignee_reference is None
                or self.previous_assignee_reference == self.target_assignee_reference
            ):
                raise ValueError("REASSIGN requires an existing assignee and a distinct target_assignee_reference")
        elif self.action == PY16QueueAction.CLOSE and self.target_assignee_reference is not None:
            raise ValueError("CLOSE must clear active assignee")
        return self


class PY16QueuePackage(FrozenGovernanceModel):
    """Queue and single-assignee operational head bound to one readiness assessment."""

    queue_entry_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope_key: Digest
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    assessment_actor_reference: ReadinessIdentifier
    revision: StrictInt = Field(ge=0, le=MAX_QUEUE_HISTORY_REVISIONS)
    queue_type: PY16QueueType
    queue_state: PY16QueueState
    assigned_to_reference: ReadinessIdentifier | None = None
    overall_status: ReadinessStatus
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    handling_tier: HandlingTier | None = None
    bundle_id: ReadinessIdentifier | None = None
    bundle_version: ReadinessIdentifier | None = None
    bundle_digest: Digest | None = None
    human_review_required: bool = True
    blocker_count: StrictInt = Field(ge=0)
    history: tuple[PY16QueueEvent, ...] = ()
    package_digest: Digest
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_submission_authorization: Literal[False] = False

    @model_validator(mode="after")
    def verify_queue_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"package_digest"}))
        if self.package_digest != expected:
            raise ValueError("queue package_digest integrity mismatch")
        if len(self.history) != self.revision:
            raise ValueError("queue revision must match history length")
        if self.queue_state == PY16QueueState.ASSIGNED and self.assigned_to_reference is None:
            raise ValueError("ASSIGNED queue state requires assigned_to_reference")
        if self.queue_state == PY16QueueState.UNASSIGNED and self.assigned_to_reference is not None:
            raise ValueError("UNASSIGNED queue state cannot retain assigned_to_reference")
        if self.queue_state == PY16QueueState.CLOSED and self.assigned_to_reference is not None:
            raise ValueError("CLOSED queue state cannot retain assigned_to_reference")
        return self
