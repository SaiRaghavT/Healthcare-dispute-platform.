"""Server-only IDR readiness scope, trusted upstream envelopes, and protected outcome contracts."""
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictStr, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    restore_snapshot,
    snapshot_digest,
    snapshot_json,
)
from ..py13_dispute_triage.governance_schemas import HandlingTier
from ..py13_dispute_triage.integration_schemas import (
    CanonicalTriageRecords,
    CanonicalTriageScope,
    IntegrationFinding,
    IntegrationModel,
    PY05TriageContext,
    PY07TriageContext,
    PY08TriageContext,
    PY11TriageContext,
    PY12TriageContext,
    TrustedTriageContext,
    UpstreamTriagePin,
)
from ..py15_negotiation_strategy.governance_schemas import NegotiationEvaluationSnapshot
from ..py15_negotiation_strategy.integration_schemas import (
    CanonicalNegotiationRecords,
    CanonicalNegotiationScope,
    CanonicalProviderRecord,
    PY13NegotiationContext,
)
from ..py15_negotiation_strategy.schemas import NegotiationAssessmentResponse
from .schemas import PY16Response, ReadinessStatus


CanonicalReadinessScope = CanonicalNegotiationScope
CanonicalReadinessRecords = CanonicalNegotiationRecords

PY05ReadinessContext = PY05TriageContext
PY07ReadinessContext = PY07TriageContext
PY08ReadinessContext = PY08TriageContext
PY11ReadinessContext = PY11TriageContext
PY12ReadinessContext = PY12TriageContext
PY13ReadinessContext = PY13NegotiationContext

ReadinessSource = Literal[
    "PY-05",
    "PY-07",
    "PY-08",
    "PY-11",
    "PY-12",
    "PY-13",
    "PY-15",
    "PY-15-HISTORY",
]
Digest = StrictStr


class UpstreamReadinessPin(UpstreamTriagePin):
    source: ReadinessSource


class TrustedReadinessContext(TrustedTriageContext):
    pins: tuple[UpstreamReadinessPin, ...] = Field(default=(), max_length=100)
    verified_evidence_references: frozenset[StrictStr] = frozenset()


class PY15AssessmentView(IntegrationModel):
    assessment_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope: CanonicalReadinessScope
    scope_key: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    revision: int = Field(ge=1)
    actor_reference: StrictStr = Field(min_length=1, max_length=256)
    created_at: AwareDatetime
    governance_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    assessment: NegotiationAssessmentResponse
    execution_authorized: Literal[False] = False
    payment_authorized: Literal[False] = False
    digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")


class PY15ReadinessContext(IntegrationModel):
    contract_version: Literal["py15-assessment-v1"]
    source_reference: StrictStr = Field(min_length=1, max_length=256)
    assessment: PY15AssessmentView
    evaluation_snapshot: NegotiationEvaluationSnapshot


class ProtectedNegotiationEventRecord(IntegrationModel):
    id: UUID
    session_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    revision: int = Field(ge=1)
    event_type: Literal[
        "SESSION_OPEN",
        "ROUND_OPEN",
        "OFFER_RECORDED",
        "COUNTEROFFER_RECORDED",
        "CONCESSION_EVALUATED",
        "HUMAN_DECISION",
        "COMMUNICATION_RECORDED",
        "OUTCOME_RECORDED",
    ]
    actor_reference: StrictStr = Field(min_length=1, max_length=256)
    created_at: AwareDatetime
    previous_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    body: dict[str, Any]
    details: dict[str, Any]
    execution_authorized: Literal[False] = False
    payment_authorized: Literal[False] = False
    send_authorized: Literal[False] = False


class PY15OutcomeHistoryContext(IntegrationModel):
    contract_version: Literal["py15-history-v1"]
    source_reference: StrictStr = Field(min_length=1, max_length=256)
    session_id: UUID
    dispute_id: UUID
    payer_organization_id: UUID
    scope: CanonicalReadinessScope
    scope_key: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    assessment_id: UUID
    assessment_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: AwareDatetime
    created_by: StrictStr = Field(min_length=1, max_length=256)
    current_revision: int = Field(ge=1)
    head_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    events: tuple[ProtectedNegotiationEventRecord, ...] = Field(min_length=1, max_length=1000)
    evaluation_snapshots: tuple[NegotiationEvaluationSnapshot, ...] = Field(min_length=1, max_length=1000)


class VerifiedNegotiationOutcome(IntegrationModel):
    status: Literal["COMPLETE_TERMINAL", "REQUIRES_REVIEW", "INCOMPLETE", "CONFLICT"]
    outcome: Literal["UNRESOLVED", "HUMAN_REPORTED_AGREEMENT", "WITHDRAWN", "CLOSED", "NO_OUTCOME"]
    session_id: UUID
    outcome_event_id: UUID | None = None
    outcome_recorded_at: AwareDatetime | None = None
    outcome_actor: StrictStr | None = None
    external_reference: StrictStr | None = None
    rationale: StrictStr | None = None
    evidence_references: tuple[StrictStr, ...] = ()
    independent_approval_event_ids: tuple[UUID, ...] = ()
    missing_information: tuple[StrictStr, ...] = ()
    conflicts: tuple[StrictStr, ...] = ()
    explanation: StrictStr


class ApplicabilityFact(IntegrationModel):
    """Typed governed applicability input; Stage 3 carries facts without granting exemptions."""

    factor: Literal[
        "jurisdiction",
        "plan_type",
        "erisa_status",
        "service_category",
        "idr_pathway",
        "batching_applicability",
        "negotiation_exemption",
        "state_vs_federal",
    ]
    availability: Literal["available", "missing", "conflict"]
    value: StrictStr | None = None
    source_reference: StrictStr | None = None
    evidence_references: tuple[StrictStr, ...] = ()
    verified_by_provider: StrictStr | None = None

    @model_validator(mode="after")
    def coherent_fact(self):
        if self.availability == "available":
            if not self.value:
                raise ValueError("available applicability fact requires a nonblank value")
        elif self.value is not None:
            raise ValueError("missing or conflicting applicability fact cannot carry a value")
        if any(not ref for ref in self.evidence_references):
            raise ValueError("evidence references must be nonblank exact strings")
        return self


class ReadinessApplicabilityInputs(IntegrationModel):
    facts: tuple[ApplicabilityFact, ...] = Field(default=(), max_length=50)
    verified_evidence_references: frozenset[StrictStr] = frozenset()

    @model_validator(mode="after")
    def unique_factors(self):
        factors = [item.factor for item in self.facts]
        if len(factors) != len(set(factors)):
            raise ValueError("duplicate applicability factor records are not allowed")
        return self


class ProviderVerifier(Protocol):
    def __call__(
        self,
        subject: str,
        source: str,
        provider: str,
        scope: CanonicalReadinessScope,
        assessment_id: str,
        payload_digest: str,
        retained_digest: str,
        now: datetime,
    ) -> bool: ...


class EvidenceVerifier(Protocol):
    def __call__(
        self,
        subject: str,
        scope: CanonicalReadinessScope,
        references: frozenset[str],
        now: datetime,
    ) -> bool: ...


class ScopedReadinessResult(IntegrationModel):
    status: Literal["READY", "UNKNOWN", "CONFLICT"]
    evaluation_at: AwareDatetime
    handling_tier: HandlingTier | None = None
    verified_negotiation_outcome: VerifiedNegotiationOutcome | None = None
    assessment_snapshot: str
    assessment_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    canonical_snapshot: str
    canonical_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    upstream_snapshot: str
    upstream_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    applicability_snapshot: str
    applicability_digest: Digest = Field(pattern=r"^[0-9a-f]{64}$")
    findings: tuple[IntegrationFinding, ...]

    @model_validator(mode="after")
    def integrity(self):
        for name in ("assessment", "canonical", "upstream", "applicability"):
            raw = getattr(self, name + "_snapshot")
            restored = restore_snapshot(raw)
            if snapshot_json(restored) != raw or snapshot_digest(restored) != getattr(self, name + "_digest"):
                raise ValueError("readiness snapshot integrity mismatch")
        response = self.assessment
        if response.assessment_timestamp != self.evaluation_at:
            raise ValueError("readiness evaluation timestamp mismatch")
        if self.status != "READY" and (
            self.handling_tier is not None
            or response.overall_status in {ReadinessStatus.READY_FOR_NEXT_STAGE, ReadinessStatus.READY_FOR_HUMAN_REVIEW}
        ):
            raise ValueError("blocked scoped readiness cannot claim ready progression")
        return self

    @property
    def assessment(self) -> PY16Response:
        return PY16Response.model_validate(restore_snapshot(self.assessment_snapshot))
