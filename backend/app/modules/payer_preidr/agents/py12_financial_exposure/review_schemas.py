"""Immutable PY-12 human-review package contracts separate from deterministic financial calculations."""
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

Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
ReviewIdentifier = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=256)]
ReviewRationale = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000)]

MAX_REVIEW_HISTORY_REVISIONS = 1000
MAX_REVIEW_PACKAGE_BYTES = 1_000_000


class PY12ReviewState(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"


class PY12ReviewAction(StrEnum):
    START = "START"
    OBSERVE = "OBSERVE"
    REQUEST_INFORMATION = "REQUEST_INFORMATION"
    COMPLETE = "COMPLETE"
    REJECT = "REJECT"


class PY12ReviewDisposition(StrEnum):
    REVIEW_RECORDED = "REVIEW_RECORDED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    ESCALATED = "ESCALATED"
    REASSESSMENT_REQUIRED = "REASSESSMENT_REQUIRED"
    REJECTED = "REJECTED"


class PY12ReviewEvent(FrozenGovernanceModel):
    revision: StrictInt = Field(ge=1)
    actor_reference: ReviewIdentifier
    occurred_at: AwareDatetime
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_id: UUID
    assessment_digest: Digest
    action: PY12ReviewAction
    disposition: PY12ReviewDisposition | None = None
    rationale: ReviewRationale
    evidence_references: tuple[ReviewIdentifier, ...] = Field(min_length=1, max_length=200)
    reviewed_scenario_ids: tuple[ReviewIdentifier, ...] = Field(default=(), max_length=100)

    _occurred = field_validator("occurred_at")(aware)

    @model_validator(mode="after")
    def valid_event_fields(self):
        if self.revision != self.expected_revision + 1:
            raise ValueError("review event revision must increment expected_revision by 1")
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references in review event")
        if len(set(self.reviewed_scenario_ids)) != len(self.reviewed_scenario_ids):
            raise ValueError("duplicate reviewed_scenario_ids in review event")
        if self.action == PY12ReviewAction.REJECT and self.disposition not in (None, PY12ReviewDisposition.REJECTED):
            raise ValueError("REJECT action requires REJECTED or omitted disposition")
        if self.action == PY12ReviewAction.COMPLETE and (
            self.disposition is None or self.disposition == PY12ReviewDisposition.REJECTED
        ):
            raise ValueError("COMPLETE action requires a non-rejected final disposition")
        return self


class PY12ReviewPackage(FrozenGovernanceModel):
    review_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    assessment_actor_reference: ReviewIdentifier
    revision: StrictInt = Field(ge=0, le=MAX_REVIEW_HISTORY_REVISIONS)
    state: PY12ReviewState
    classified_assumptions_digest: Digest
    review_reasons: tuple[ReviewIdentifier, ...] = ()
    conflict_codes: tuple[ReviewIdentifier, ...] = ()
    missing_information: tuple[ReviewIdentifier, ...] = ()
    history: tuple[PY12ReviewEvent, ...] = ()
    package_digest: Digest
    is_legal_determination: Literal[False] = False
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
        if self.state == PY12ReviewState.NOT_REQUIRED:
            if (
                self.revision != 0
                or self.history
                or self.review_reasons
                or self.conflict_codes
                or self.missing_information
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
