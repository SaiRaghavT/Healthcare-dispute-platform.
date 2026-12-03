"""Immutable PY-16 human-review, blocker, corrective-action, and reassessment contracts."""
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
from ..py13_dispute_triage.governance_schemas import HandlingTier
from .schemas import Dimension, ReadinessStatus

Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
ReadinessIdentifier = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=256)
]
ReadinessRationale = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000)
]
ReadinessRole = Literal["GRANT_ADMIN", "ASSESSOR", "REVIEWER", "SUPERVISOR"]

MAX_REVIEW_HISTORY_REVISIONS = 1000
MAX_REVIEW_PACKAGE_BYTES = 1_000_000


class PY16ReviewState(StrEnum):
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    REASSESSMENT_REQUIRED = "REASSESSMENT_REQUIRED"


class PY16ReviewAction(StrEnum):
    START = "START"
    OBSERVE = "OBSERVE"
    REQUEST_INFORMATION = "REQUEST_INFORMATION"
    REQUEST_REASSESSMENT = "REQUEST_REASSESSMENT"
    COMPLETE = "COMPLETE"
    REJECT = "REJECT"


class PY16ReviewDisposition(StrEnum):
    APPROVED_FOR_HANDOFF = "APPROVED_FOR_HANDOFF"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    ESCALATED = "ESCALATED"
    REASSESSMENT_REQUIRED = "REASSESSMENT_REQUIRED"
    REJECTED = "REJECTED"


class PY16BlockerState(StrEnum):
    OPEN = "OPEN"
    MITIGATED = "MITIGATED"
    RESOLVED = "RESOLVED"
    REOPENED = "REOPENED"


class PY16BlockerRecord(FrozenGovernanceModel):
    blocker_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    dimension: Dimension
    finding_code: ReadinessIdentifier
    status: PY16BlockerState
    severity: Literal["CRITICAL", "HIGH", "REVIEW"]
    description: ReadinessRationale
    evidence_references: tuple[ReadinessIdentifier, ...] = ()
    digest: Digest

    @model_validator(mode="after")
    def verify_digest(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"digest"}))
        if self.digest != expected:
            raise ValueError("blocker record digest integrity mismatch")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in blocker record")
        return self


class PY16CorrectiveActionRecord(FrozenGovernanceModel):
    action_id: UUID
    blocker_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    actor_reference: ReadinessIdentifier
    actor_role: Literal["ASSESSOR", "REVIEWER", "SUPERVISOR"]
    occurred_at: AwareDatetime
    action_summary: ReadinessRationale
    target_status: PY16BlockerState
    evidence_references: tuple[ReadinessIdentifier, ...] = Field(min_length=1, max_length=200)
    requires_reassessment: bool = True
    digest: Digest

    _occurred = field_validator("occurred_at")(aware)

    @model_validator(mode="after")
    def verify_action_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"digest"}))
        if self.digest != expected:
            raise ValueError("corrective action digest integrity mismatch")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in corrective action")
        return self


class PY16ReassessmentRecord(FrozenGovernanceModel):
    reassessment_id: UUID
    dispute_id: UUID
    scope_key: Digest
    prior_assessment_id: UUID
    prior_assessment_revision: StrictInt = Field(ge=1)
    prior_assessment_digest: Digest
    prior_review_id: UUID | None = None
    prior_review_digest: Digest | None = None
    new_assessment_id: UUID | None = None
    new_assessment_revision: StrictInt | None = Field(default=None, ge=2)
    new_assessment_digest: Digest | None = None
    requested_by_reference: ReadinessIdentifier
    requested_by_role: Literal["ASSESSOR", "REVIEWER", "SUPERVISOR"]
    requested_at: AwareDatetime
    trigger_reason: ReadinessRationale
    corrective_action_ids: tuple[UUID, ...] = ()
    evidence_references: tuple[ReadinessIdentifier, ...] = Field(min_length=1, max_length=200)
    digest: Digest

    _requested = field_validator("requested_at")(aware)

    @model_validator(mode="after")
    def verify_reassessment_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"digest"}))
        if self.digest != expected:
            raise ValueError("reassessment record digest integrity mismatch")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in reassessment record")
        if (self.new_assessment_id is None) != (self.new_assessment_digest is None):
            raise ValueError("new assessment id and digest must be paired")
        if self.new_assessment_id == self.prior_assessment_id:
            raise ValueError("reassessment must produce a distinct assessment_id")
        if (
            self.new_assessment_revision is not None
            and self.new_assessment_revision <= self.prior_assessment_revision
        ):
            raise ValueError("reassessment revision must advance strictly beyond prior revision")
        return self


class PY16ReviewEvent(FrozenGovernanceModel):
    revision: StrictInt = Field(ge=1)
    actor_reference: ReadinessIdentifier
    actor_role: Literal["ASSESSOR", "REVIEWER", "SUPERVISOR"]
    occurred_at: AwareDatetime
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    action: PY16ReviewAction
    disposition: PY16ReviewDisposition | None = None
    rationale: ReadinessRationale
    evidence_references: tuple[ReadinessIdentifier, ...] = Field(min_length=1, max_length=200)

    _occurred = field_validator("occurred_at")(aware)

    @model_validator(mode="after")
    def valid_event_fields(self):
        if self.revision != self.expected_revision + 1:
            raise ValueError("review event revision must increment expected_revision by 1")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in review event")
        if self.action == PY16ReviewAction.REJECT and self.disposition not in (
            None,
            PY16ReviewDisposition.REJECTED,
        ):
            raise ValueError("REJECT requires REJECTED or omitted disposition")
        if self.action == PY16ReviewAction.REQUEST_REASSESSMENT and self.disposition not in (
            None,
            PY16ReviewDisposition.REASSESSMENT_REQUIRED,
        ):
            raise ValueError("REQUEST_REASSESSMENT requires REASSESSMENT_REQUIRED or omitted disposition")
        if self.action == PY16ReviewAction.COMPLETE:
            if self.disposition in (None, PY16ReviewDisposition.REJECTED, PY16ReviewDisposition.REASSESSMENT_REQUIRED):
                raise ValueError("COMPLETE requires APPROVED_FOR_HANDOFF, ACKNOWLEDGED, or ESCALATED disposition")
        return self


class PY16ReviewPackage(FrozenGovernanceModel):
    review_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope_key: Digest
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    assessment_actor_reference: ReadinessIdentifier
    revision: StrictInt = Field(ge=0, le=MAX_REVIEW_HISTORY_REVISIONS)
    state: PY16ReviewState
    overall_status: ReadinessStatus
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    handling_tier: HandlingTier | None = None
    bundle_id: ReadinessIdentifier | None = None
    bundle_version: ReadinessIdentifier | None = None
    bundle_digest: Digest | None = None
    release_digest: Digest | None = None
    explanation_digest: Digest
    verified_evidence_references: tuple[ReadinessIdentifier, ...] = ()
    blocker_ids: tuple[UUID, ...] = ()
    corrective_action_ids: tuple[UUID, ...] = ()
    human_review_reasons: tuple[ReadinessIdentifier, ...] = ()
    missing_requirements: tuple[ReadinessIdentifier, ...] = ()
    disposition: PY16ReviewDisposition | None = None
    history: tuple[PY16ReviewEvent, ...] = ()
    package_digest: Digest
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_submission_authorization: Literal[False] = False

    @model_validator(mode="after")
    def verify_package_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"package_digest"}))
        if self.package_digest != expected:
            raise ValueError("review package_digest integrity mismatch")
        if len(self.history) != self.revision:
            raise ValueError("review package revision must match history length")
        if self.state == PY16ReviewState.PENDING and self.disposition is not None and self.revision == 0:
            raise ValueError("initial PENDING review package cannot carry a final disposition")
        if self.state == PY16ReviewState.COMPLETED and self.disposition not in {
            PY16ReviewDisposition.APPROVED_FOR_HANDOFF,
            PY16ReviewDisposition.ACKNOWLEDGED,
            PY16ReviewDisposition.ESCALATED,
        }:
            raise ValueError("COMPLETED review package requires a completed non-rejected disposition")
        if self.state == PY16ReviewState.REJECTED and self.disposition != PY16ReviewDisposition.REJECTED:
            raise ValueError("REJECTED review package requires REJECTED disposition")
        if (
            self.state == PY16ReviewState.REASSESSMENT_REQUIRED
            and self.disposition != PY16ReviewDisposition.REASSESSMENT_REQUIRED
        ):
            raise ValueError("REASSESSMENT_REQUIRED review package requires matching disposition")
        for idx, event in enumerate(self.history, start=1):
            if event.revision != idx:
                raise ValueError("review event revision sequence invalid")
            if event.assessment_id != self.assessment_id or event.assessment_digest != self.assessment_digest:
                raise ValueError("review event assessment binding mismatch")
            if event.actor_reference == self.assessment_actor_reference and event.action != PY16ReviewAction.REQUEST_REASSESSMENT:
                raise ValueError("maker-checker violation in review history")
        return self
