"""Immutable downstream handoff preparation contracts; never authorizes automatic IDR filing."""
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
from ..py12_financial_exposure.integration_schemas import CanonicalClaimSelection
from ..py13_dispute_triage.governance_schemas import HandlingTier
from .review_schemas import Digest, ReadinessIdentifier, ReadinessRationale
from .schemas import Dimension, ReadinessStatus

REQUIRED_UPSTREAM_PIN_SOURCES = frozenset(
    {"PY-05", "PY-07", "PY-08", "PY-11", "PY-12", "PY-13", "PY-15", "PY-15-HISTORY"}
)


class PY16HandoffStatus(StrEnum):
    PREPARED = "PREPARED"
    INVALIDATED_BY_REASSESSMENT = "INVALIDATED_BY_REASSESSMENT"


class PY16DownstreamHandoffPackage(FrozenGovernanceModel):
    handoff_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope_key: Digest
    canonical_scope_digest: Digest
    claims: tuple[CanonicalClaimSelection, ...] = Field(min_length=1, max_length=100)
    negotiation_cycle_id: ReadinessIdentifier
    assessment_id: UUID
    assessment_revision: StrictInt = Field(ge=1)
    assessment_digest: Digest
    head_revision: StrictInt = Field(ge=1)
    review_id: UUID
    review_revision: StrictInt = Field(ge=1)
    review_package_digest: Digest
    reviewer_reference: ReadinessIdentifier
    review_completed_at: AwareDatetime
    overall_status: Literal[ReadinessStatus.READY_FOR_NEXT_STAGE, ReadinessStatus.READY_FOR_HUMAN_REVIEW]
    handling_tier: HandlingTier
    exempted_dimensions: tuple[Dimension, ...] = ()
    bundle_id: ReadinessIdentifier
    bundle_version: ReadinessIdentifier
    bundle_digest: Digest
    release_digest: Digest
    upstream_pin_digests: dict[ReadinessIdentifier, Digest]
    verified_evidence_references: tuple[ReadinessIdentifier, ...] = Field(min_length=1, max_length=500)
    status: PY16HandoffStatus = PY16HandoffStatus.PREPARED
    prepared_by_reference: ReadinessIdentifier
    prepared_at: AwareDatetime
    rationale: ReadinessRationale
    handoff_digest: Digest
    is_submission_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False
    is_legal_determination: Literal[False] = False
    is_payment_authorization: Literal[False] = False

    _completed = field_validator("review_completed_at")(aware)
    _prepared = field_validator("prepared_at")(aware)

    @model_validator(mode="after")
    def verify_handoff_integrity(self):
        expected = snapshot_digest(self.model_dump(mode="python", exclude={"handoff_digest"}))
        if self.handoff_digest != expected:
            raise ValueError("handoff_digest integrity mismatch")
        if self.assessment_revision != self.head_revision:
            raise ValueError("handoff cannot bind superseded assessment revision")
        if set(self.upstream_pin_digests) != REQUIRED_UPSTREAM_PIN_SOURCES:
            raise ValueError("handoff must bind all eight canonical upstream assessment pins")
        if len(set(self.verified_evidence_references)) != len(self.verified_evidence_references):
            raise ValueError("duplicate verified_evidence_references in handoff package")
        return self
