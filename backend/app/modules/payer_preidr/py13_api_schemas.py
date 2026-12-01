"""Protected PY-13 Stage 5A API & authorization contracts; operational routers are deferred to Stage 5B."""
from __future__ import annotations

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from .agents.py12_financial_exposure.integration_schemas import CanonicalClaimSelection
from .agents.py13_dispute_triage.governance_schemas import (
    HandlingTier,
    TriageBundleVersion,
    TriageExplanationPackage,
)
from .agents.py13_dispute_triage.integration_schemas import CanonicalTriageScope
from .agents.py13_dispute_triage.queue_schemas import (
    PY13QueueAction,
    PY13QueueEvent,
    PY13QueueState,
    PY13QueueType,
)
from .agents.py13_dispute_triage.review_schemas import (
    PY13ReviewAction,
    PY13ReviewDisposition,
    PY13ReviewEvent,
    PY13ReviewState,
)
from .agents.py13_dispute_triage.schemas import PriorityLevel, TriageAssessmentResponse

Digest = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[StrictStr, Field(min_length=1, max_length=256)]
Rationale = Annotated[StrictStr, Field(min_length=1, max_length=4000)]

PY13_CONCEAL_HTTP_STATUS = 404
PY13_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "GRANT_ADMIN": frozenset({"grant.provision", "grant.revoke", "grant.list", "audit.read"}),
    "ASSESSOR": frozenset({"assessment.execute", "assessment.read", "review.create", "review.read", "queue.enqueue", "queue.read"}),
    "REVIEWER": frozenset(
        {
            "assessment.read",
            "review.create",
            "review.read",
            "review.start",
            "review.observe",
            "review.request_information",
            "review.complete",
            "queue.read",
            "queue.start_review",
            "queue.complete",
        }
    ),
    "SUPERVISOR": frozenset(
        {
            "assessment.execute",
            "assessment.read",
            "review.create",
            "review.read",
            "review.start",
            "review.observe",
            "review.request_information",
            "review.complete",
            "review.reject",
            "queue.read",
            "queue.enqueue",
            "queue.assign",
            "queue.reassign",
            "queue.escalate",
            "queue.start_review",
            "queue.complete",
            "queue.close",
            "audit.read",
        }
    ),
}


class PY13APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class AssessTriageBody(PY13APIModel):
    """POST /api/v1/py13/disputes/{dispute_id}/assessments request body.

    Clients specify canonical scope and operational flags only; authoritative rules, priorities,
    tiers, actor identities, canonical records, upstream pins, and tier signals are server-loaded.
    """

    claims: tuple[CanonicalClaimSelection, ...] = Field(min_length=1, max_length=100)
    negotiation_cycle_id: Identifier | None = None
    correlation_id: Identifier
    expected_head_revision: StrictInt = Field(default=0, ge=0)
    expected_head_digest: Digest | None = None
    requested_bundle: TriageBundleVersion | None = None
    caller_scope_hints: dict[StrictStr, StrictStr | StrictBool | StrictInt] = Field(default_factory=dict)
    prepare_review: StrictBool = False
    enqueue: StrictBool = True

    @field_validator("caller_scope_hints")
    @classmethod
    def valid_scope_hints(cls, value: dict[str, str | bool | int]):
        for key in value:
            if not re.fullmatch(r"(jurisdiction_context|plan_context|payer_context|service_context)\.[A-Za-z][A-Za-z0-9_]*", key):
                raise ValueError("unsupported caller_scope_hints path")
        return value

    @model_validator(mode="after")
    def validate_scope_and_cas(self):
        if len({c.claim_id for c in self.claims}) != len(self.claims):
            raise ValueError("duplicate claim selections are not allowed")
        all_lines = [lid for c in self.claims for lid in c.line_ids]
        if len(set(all_lines)) != len(all_lines):
            raise ValueError("duplicate line selections across claims are not allowed")
        if (self.expected_head_revision == 0) != (self.expected_head_digest is None):
            raise ValueError("expected_head_revision and expected_head_digest must be paired")
        return self


class TriageAssessmentView(PY13APIModel):
    """Response for POST/GET dispute triage assessments and GET assessment by ID."""

    assessment_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope: CanonicalTriageScope
    scope_key: Digest
    revision: StrictInt = Field(ge=1)
    actor_reference: Identifier
    created_at: AwareDatetime
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    priority_status: Literal["CONFIGURED", "UNCONFIGURED", "INSUFFICIENT_DATA", "UNKNOWN", "CONFLICT"]
    priority: PriorityLevel | None = None
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    handling_tier: HandlingTier | None = None
    assessment: TriageAssessmentResponse
    explanation: TriageExplanationPackage
    governance_digest: Digest
    canonical_digest: Digest
    upstream_digest: Digest
    runtime_digest: Digest
    bundle_id: Identifier | None = None
    bundle_version: Identifier | None = None
    bundle_digest: Digest | None = None
    release_digest: Digest | None = None
    review_id: UUID | None = None
    queue_entry_id: UUID | None = None
    digest: Digest
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False


class CreateTriageReviewBody(PY13APIModel):
    """POST /api/v1/py13/assessments/{assessment_id}/reviews request body."""

    expected_assessment_digest: Digest
    correlation_id: Identifier | None = None


class TriageReviewTransitionBody(PY13APIModel):
    """POST /api/v1/py13/reviews/{review_id}/transitions request body."""

    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_digest: Digest
    action: PY13ReviewAction
    disposition: PY13ReviewDisposition | None = None
    rationale: Rationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_transition_body(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        if self.action == PY13ReviewAction.REJECT and self.disposition not in (None, PY13ReviewDisposition.REJECTED):
            raise ValueError("REJECT requires REJECTED or omitted disposition")
        if self.action == PY13ReviewAction.COMPLETE and (
            self.disposition is None or self.disposition == PY13ReviewDisposition.REJECTED
        ):
            raise ValueError("COMPLETE requires a non-rejected final disposition")
        return self


class TriageReviewView(PY13APIModel):
    """Response for POST review, GET review, and POST review transition."""

    review_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    assessment_actor_reference: Identifier
    revision: StrictInt = Field(ge=0)
    state: PY13ReviewState
    priority_status: Literal["CONFIGURED", "UNCONFIGURED", "INSUFFICIENT_DATA", "UNKNOWN", "CONFLICT"]
    priority: PriorityLevel | None = None
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    handling_tier: HandlingTier | None = None
    explanation_digest: Digest
    review_reasons: tuple[Identifier, ...] = ()
    conflict_codes: tuple[Identifier, ...] = ()
    missing_information: tuple[Identifier, ...] = ()
    escalation_required: StrictBool = False
    package_digest: Digest
    history: tuple[PY13ReviewEvent, ...] = ()
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False


class TriageQueueQueryParams(PY13APIModel):
    """GET /api/v1/py13/disputes/{dispute_id}/queues query contract."""

    queue_type: PY13QueueType | None = None
    queue_state: PY13QueueState | None = None
    assigned_to_reference: Identifier | None = None
    priority: PriorityLevel | None = None
    handling_tier: HandlingTier | None = None
    offset: StrictInt = Field(default=0, ge=0)
    limit: StrictInt = Field(default=50, ge=1, le=100)


class TriageQueueTransitionBody(PY13APIModel):
    """POST /api/v1/py13/queues/{queue_entry_id}/transitions request body."""

    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_digest: Digest
    action: PY13QueueAction
    target_assignee_reference: Identifier | None = None
    rationale: Rationale
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_queue_transition_body(self):
        if len(set(self.evidence_references)) != len(self.evidence_references):
            raise ValueError("duplicate evidence_references")
        if self.action in {PY13QueueAction.ASSIGN, PY13QueueAction.REASSIGN} and self.target_assignee_reference is None:
            raise ValueError(f"{self.action.value} requires target_assignee_reference")
        if self.action == PY13QueueAction.CLOSE and self.target_assignee_reference is not None:
            raise ValueError("CLOSE cannot specify target_assignee_reference")
        return self


class TriageQueueView(PY13APIModel):
    """Response for GET queues and POST queue transitions."""

    queue_entry_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    revision: StrictInt = Field(ge=0)
    queue_type: PY13QueueType
    queue_state: PY13QueueState
    assigned_to_reference: Identifier | None = None
    priority_status: Literal["CONFIGURED", "UNCONFIGURED", "INSUFFICIENT_DATA", "UNKNOWN", "CONFLICT"]
    priority: PriorityLevel | None = None
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    tier_status: Literal["ASSIGNED", "UNKNOWN", "CONFLICT", "UNCONFIGURED"]
    handling_tier: HandlingTier | None = None
    bundle_id: Identifier | None = None
    bundle_version: Identifier | None = None
    bundle_digest: Digest | None = None
    escalation_required: StrictBool = False
    escalation_reasons: tuple[Identifier, ...] = ()
    human_review_required: StrictBool = True
    package_digest: Digest
    history: tuple[PY13QueueEvent, ...] = ()
    is_legal_determination: Literal[False] = False
    is_financial_decision: Literal[False] = False
    is_settlement_authorization: Literal[False] = False
    is_payment_authorization: Literal[False] = False
    is_filing_authorization: Literal[False] = False


class TriageAuditEventView(PY13APIModel):
    """Typed projection of an immutable PY-13 audit or grant-change event."""

    event_id: UUID
    dispute_id: UUID
    assessment_id: UUID | None = None
    review_id: UUID | None = None
    queue_entry_id: UUID | None = None
    revision: StrictInt | None = None
    actor_reference: Identifier
    operation: Identifier
    occurred_at: AwareDatetime
    payload_digest: Digest
