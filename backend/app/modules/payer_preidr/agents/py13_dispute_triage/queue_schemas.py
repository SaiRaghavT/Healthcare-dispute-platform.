"""Immutable PY-13 triage queue and single-assignee operational routing contracts."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    FrozenGovernanceModel,
    snapshot_digest,
)
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import HandlingTier
from .review_schemas import Digest, ReviewIdentifier, ReviewRationale
from .schemas import PriorityLevel

MAX_QUEUE_HISTORY_REVISIONS = 1000
MAX_QUEUE_PACKAGE_BYTES = 1_000_000


class PY13QueueType(StrEnum):
    STANDARD = "STANDARD"
    ESCALATION = "ESCALATION"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class PY13QueueState(StrEnum):
    UNASSIGNED = "UNASSIGNED"
    ASSIGNED = "ASSIGNED"
    ESCALATED = "ESCALATED"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    CLOSED = "CLOSED"


class PY13QueueAction(StrEnum):
    ASSIGN = "ASSIGN"
    REASSIGN = "REASSIGN"
    ESCALATE = "ESCALATE"
    START_REVIEW = "START_REVIEW"
    COMPLETE = "COMPLETE"
    CLOSE = "CLOSE"


class PY13QueueEvent(FrozenGovernanceModel):
    revision: StrictInt = Field(ge=1)
    actor_reference: ReviewIdentifier
    occurred_at: AwareDatetime
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_digest: Digest
    action: PY13QueueAction
    target_queue_type: PY13QueueType
    target_state: PY13QueueState
    previous_assignee_reference: ReviewIdentifier | None = None
    target_assignee_reference: ReviewIdentifier | None = None
    rationale: ReviewRationale
    evidence_references: tuple[ReviewIdentifier, ...] = Field(min_length=1, max_length=200)

    _occurred = field_validator("occurred_at")(aware)

    @model_validator(mode="after")
    def valid_queue_event(self):
        if self.revision != self.expected_revision + 1:
            raise ValueError("queue event revision must increment expected_revision by 1")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in queue event")
        if self.action == PY13QueueAction.ASSIGN:
            if self.previous_assignee_reference is not None or self.target_assignee_reference is None:
                raise ValueError("ASSIGN requires no active assignee and an explicit target_assignee_reference")
        elif self.action == PY13QueueAction.REASSIGN:
            if (
                self.previous_assignee_reference is None
                or self.target_assignee_reference is None
                or self.previous_assignee_reference == self.target_assignee_reference
            ):
                raise ValueError("REASSIGN requires an existing assignee and a distinct target_assignee_reference")
        elif self.action == PY13QueueAction.CLOSE and self.target_assignee_reference is not None:
            raise ValueError("CLOSE must clear active assignee")
        return self


class PY13QueuePackage(FrozenGovernanceModel):
    """Queue and active assignment head keeping urgency priority separate from FR-026 handling tier."""

    queue_entry_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    revision: StrictInt = Field(ge=0, le=MAX_QUEUE_HISTORY_REVISIONS)
    queue_type: PY13QueueType
    queue_state: PY13QueueState
    assigned_to_reference: ReviewIdentifier | None = None
    priority_status: Literal["CONFIGURED", "UNCONFIGURED", "INSUFFICIENT_DATA", "UNKNOWN", "CONFLICT"]
    priority: PriorityLevel | None = None
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    handling_tier: HandlingTier | None = None
    bundle_id: ReviewIdentifier | None = None
    bundle_version: ReviewIdentifier | None = None
    bundle_digest: Digest | None = None
    escalation_required: bool = False
    escalation_reasons: tuple[ReviewIdentifier, ...] = ()
    human_review_required: bool = True
    history: tuple[PY13QueueEvent, ...] = ()
    package_digest: Digest
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False

    @model_validator(mode="after")
    def verify_queue_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"package_digest"}))
        if self.package_digest != expected:
            raise ValueError("queue package_digest integrity mismatch")
        if len(self.history) != self.revision:
            raise ValueError("queue package revision must match history length")
        if self.priority_status != "CONFIGURED" and self.priority is not None:
            raise ValueError("unconfigured priority_status cannot emit a priority")
        if self.selection_status != "SELECTED" and (self.priority is not None or self.handling_tier is not None):
            raise ValueError("unselected bundle cannot emit priority or handling_tier")
        if self.tier_status != "ASSIGNED" and self.handling_tier is not None:
            raise ValueError("unassigned tier_status cannot carry handling_tier")
        if self.queue_state == PY13QueueState.ASSIGNED and self.assigned_to_reference is None:
            raise ValueError("ASSIGNED queue state requires an active assignee")
        if self.queue_state in {PY13QueueState.UNASSIGNED, PY13QueueState.CLOSED} and self.assigned_to_reference is not None:
            raise ValueError("UNASSIGNED or CLOSED queue state cannot hold an active assignee")
        for idx, event in enumerate(self.history):
            if event.revision != idx + 1 or event.expected_revision != idx:
                raise ValueError("queue event chain revision mismatch")
            if event.assessment_id != self.assessment_id or event.assessment_digest != self.assessment_digest:
                raise ValueError("queue event assessment binding mismatch")
        return self
