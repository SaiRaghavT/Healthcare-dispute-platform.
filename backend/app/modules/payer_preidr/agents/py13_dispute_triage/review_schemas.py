"""Immutable PY-13 human-review package contracts separate from deterministic triage scoring and handling tiers."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt, StringConstraints, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    FrozenGovernanceModel,
    snapshot_digest,
)
from ..py08_deadline_compliance.governance_schemas import aware
from .governance_schemas import HandlingTier
from .schemas import PriorityLevel

Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
ReviewIdentifier = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=256)]
ReviewRationale = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000)]

MAX_REVIEW_HISTORY_REVISIONS = 1000
MAX_REVIEW_PACKAGE_BYTES = 1_000_000


class PY13ReviewState(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"


class PY13ReviewAction(StrEnum):
    START = "START"
    OBSERVE = "OBSERVE"
    REQUEST_INFORMATION = "REQUEST_INFORMATION"
    COMPLETE = "COMPLETE"
    REJECT = "REJECT"


class PY13ReviewDisposition(StrEnum):
    REVIEW_RECORDED = "REVIEW_RECORDED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    ESCALATED = "ESCALATED"
    REASSESSMENT_REQUIRED = "REASSESSMENT_REQUIRED"
    REJECTED = "REJECTED"


class PY13ReviewEvent(FrozenGovernanceModel):
    revision: StrictInt = Field(ge=1)
    actor_reference: ReviewIdentifier
    occurred_at: AwareDatetime
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_digest: Digest
    action: PY13ReviewAction
    disposition: PY13ReviewDisposition | None = None
    rationale: ReviewRationale
    evidence_references: tuple[ReviewIdentifier, ...] = Field(min_length=1, max_length=200)

    _occurred = field_validator("occurred_at")(aware)

    @model_validator(mode="after")
    def valid_event_fields(self):
        if self.revision != self.expected_revision + 1:
            raise ValueError("review event revision must increment expected_revision by 1")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in review event")
        if self.action == PY13ReviewAction.REJECT and self.disposition not in (None, PY13ReviewDisposition.REJECTED):
            raise ValueError("REJECT action requires REJECTED or omitted disposition")
        if self.action == PY13ReviewAction.COMPLETE and (
            self.disposition is None or self.disposition == PY13ReviewDisposition.REJECTED
        ):
            raise ValueError("COMPLETE action requires a non-rejected final disposition")
        return self


class PY13ReviewPackage(FrozenGovernanceModel):
    review_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    assessment_actor_reference: ReviewIdentifier
    revision: StrictInt = Field(ge=0, le=MAX_REVIEW_HISTORY_REVISIONS)
    state: PY13ReviewState
    priority_status: Literal["CONFIGURED", "UNCONFIGURED", "INSUFFICIENT_DATA", "UNKNOWN", "CONFLICT"]
    priority: PriorityLevel | None = None
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    handling_tier: HandlingTier | None = None
    explanation_digest: Digest
    review_reasons: tuple[ReviewIdentifier, ...] = ()
    conflict_codes: tuple[ReviewIdentifier, ...] = ()
    missing_information: tuple[ReviewIdentifier, ...] = ()
    escalation_required: bool = False
    history: tuple[PY13ReviewEvent, ...] = ()
    package_digest: Digest
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False

    @model_validator(mode="after")
    def verify_package_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"package_digest"}))
        if self.package_digest != expected:
            raise ValueError("review package_digest integrity mismatch")
        if len(self.history) != self.revision:
            raise ValueError("review package revision must match history length")
        if self.priority_status != "CONFIGURED" and self.priority is not None:
            raise ValueError("non-configured review binding cannot hold priority")
        if self.tier_status != "ASSIGNED" and self.handling_tier is not None:
            raise ValueError("unassigned review binding cannot hold handling_tier")
        if self.state == PY13ReviewState.NOT_REQUIRED:
            if (
                self.revision != 0
                or self.history
                or self.review_reasons
                or self.conflict_codes
                or self.missing_information
                or self.escalation_required
            ):
                raise ValueError("NOT_REQUIRED review cannot hold transitions or unresolved review reasons")
        for idx, event in enumerate(self.history):
            if event.revision != idx + 1 or event.expected_revision != idx:
                raise ValueError("review event chain revision mismatch")
            if event.assessment_id != self.assessment_id or event.assessment_digest != self.assessment_digest:
                raise ValueError("review event assessment binding mismatch")
            if event.actor_reference == self.assessment_actor_reference:
                raise ValueError("maker_checker_violation: reviewer cannot equal assessment creator")
        return self
