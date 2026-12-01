"""Protected PY-12 API envelopes; trusted financial rule bundles, releases, and canonical trust never come from HTTP bodies."""
from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator

from .agents.py12_financial_exposure.governance_schemas import FinancialBundleVersion
from .agents.py12_financial_exposure.integration_schemas import CanonicalClaimSelection, CanonicalFinancialScope, ScopedFinancialSummary
from .agents.py12_financial_exposure.review_schemas import (
    PY12ReviewAction,
    PY12ReviewDisposition,
    PY12ReviewEvent,
    PY12ReviewState,
    ReviewRationale,
)
from .agents.py12_financial_exposure.schemas import FinancialAssessmentResponse, MAX_SCENARIOS, ScenarioAssumption

Digest = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[StrictStr, Field(min_length=1, max_length=256)]


class PY12APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class AssessFinancialBody(PY12APIModel):
    """POST /api/v1/py12/disputes/{dispute_id}/assessments request body.

    Callers supply claim/line scope and illustrative scenario parameters only; trusted
    canonical data, rule bundles, release attestations, and upstream pins are server-loaded.
    """

    claims: tuple[CanonicalClaimSelection, ...] = Field(min_length=1, max_length=100)
    negotiation_cycle_id: Identifier | None = None
    scenarios: tuple[ScenarioAssumption, ...] = Field(default=(), max_length=MAX_SCENARIOS)
    correlation_id: Identifier
    expected_head_revision: StrictInt = Field(default=0, ge=0)
    expected_head_digest: Digest | None = None
    requested_bundle: FinancialBundleVersion | None = None
    caller_scope_hints: dict[StrictStr, StrictStr | StrictBool | StrictInt] = Field(default_factory=dict)
    prepare_review: StrictBool = False

    @model_validator(mode="after")
    def validate_scope_and_cas(self):
        if len({c.claim_id for c in self.claims}) != len(self.claims):
            raise ValueError("duplicate claim selections are not allowed")
        all_lines = [lid for c in self.claims for lid in c.line_ids]
        if len(set(all_lines)) != len(all_lines):
            raise ValueError("duplicate line selections across claims are not allowed")
        if len({s.scenario_id for s in self.scenarios}) != len(self.scenarios):
            raise ValueError("duplicate scenario_id values are not allowed")
        if (self.expected_head_revision == 0) != (self.expected_head_digest is None):
            raise ValueError("expected_head_revision and expected_head_digest must be paired")
        return self


class FinancialAssessmentView(PY12APIModel):
    """Response for POST/GET dispute assessments and GET assessment by ID."""

    assessment_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope: CanonicalFinancialScope
    scope_key: Digest
    revision: StrictInt = Field(ge=1)
    actor_reference: Identifier
    created_at: AwareDatetime
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    evaluation_status: Literal["PASS", "NEEDS_REVIEW", "UNKNOWN", "CONFLICT"]
    assessment: FinancialAssessmentResponse
    summary: ScopedFinancialSummary
    governance_digest: Digest
    canonical_digest: Digest
    upstream_digest: Digest
    runtime_digest: Digest
    bundle_id: Identifier | None = None
    bundle_version: Identifier | None = None
    bundle_digest: Digest | None = None
    release_digest: Digest | None = None
    review_id: UUID | None = None
    digest: Digest
    is_legal_determination: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False


class CreateFinancialReviewBody(PY12APIModel):
    """POST /api/v1/py12/assessments/{assessment_id}/reviews request body."""

    expected_assessment_digest: Digest
    correlation_id: Identifier | None = None


class FinancialReviewTransitionBody(PY12APIModel):
    """POST /api/v1/py12/reviews/{review_id}/transitions request body."""

    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_digest: Digest
    action: PY12ReviewAction
    disposition: PY12ReviewDisposition | None = None
    rationale: ReviewRationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)
    reviewed_scenario_ids: tuple[Identifier, ...] = Field(default=(), max_length=100)

    @model_validator(mode="after")
    def validate_transition_body(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        if len(set(self.reviewed_scenario_ids)) != len(self.reviewed_scenario_ids):
            raise ValueError("duplicate reviewed_scenario_ids")
        if self.action == PY12ReviewAction.REJECT and self.disposition not in (None, PY12ReviewDisposition.REJECTED):
            raise ValueError("REJECT requires REJECTED or omitted disposition")
        if self.action == PY12ReviewAction.COMPLETE and (
            self.disposition is None or self.disposition == PY12ReviewDisposition.REJECTED
        ):
            raise ValueError("COMPLETE requires a non-rejected final disposition")
        return self


class FinancialReviewView(PY12APIModel):
    """Response for POST review, GET review, and POST review transition."""

    review_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    assessment_actor_reference: Identifier
    revision: StrictInt = Field(ge=0)
    state: PY12ReviewState
    classified_assumptions_digest: Digest
    review_reasons: tuple[Identifier, ...] = ()
    conflict_codes: tuple[Identifier, ...] = ()
    missing_information: tuple[Identifier, ...] = ()
    package_digest: Digest
    history: tuple[PY12ReviewEvent, ...] = ()
    is_legal_determination: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False


class FinancialAuditEventView(PY12APIModel):
    """Typed projection of an immutable PY-12 audit event."""

    event_id: UUID
    dispute_id: UUID
    assessment_id: UUID | None = None
    review_id: UUID | None = None
    revision: StrictInt | None = None
    actor_reference: Identifier
    operation: Identifier
    occurred_at: AwareDatetime
    payload_digest: Digest
