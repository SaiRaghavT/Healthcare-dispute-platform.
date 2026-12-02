"""Server-only negotiation scope and protected upstream contracts."""
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictStr, model_validator

from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest, snapshot_json
from ..py13_dispute_triage.integration_schemas import (
    IntegrationModel, IntegrationFinding, CanonicalTriageScope, CanonicalTriageRecords,
    UpstreamTriagePin, TrustedTriageContext,
)
from ..py13_dispute_triage.governance_schemas import HandlingTier, TriageEvaluationSnapshot
from ...py13_api_schemas import TriageAssessmentView
from .schemas import NegotiationAssessmentResponse


CanonicalNegotiationScope = CanonicalTriageScope


class CanonicalProviderRecord(IntegrationModel):
    dispute_id: UUID
    provider_organization_id: UUID
    opposing_organization_type: Literal['PROVIDER']
    organization_type: Literal['PROVIDER']
    is_active: Literal[True]


class CanonicalNegotiationRecords(CanonicalTriageRecords):
    provider: CanonicalProviderRecord


class UpstreamNegotiationPin(UpstreamTriagePin):
    source: Literal['PY-05', 'PY-07', 'PY-08', 'PY-11', 'PY-12', 'PY-13']


class TrustedNegotiationContext(TrustedTriageContext):
    pins: tuple[UpstreamNegotiationPin, ...] = Field(default=(), max_length=100)


class PY13NegotiationContext(IntegrationModel):
    contract_version: Literal['py13-assessment-v1']
    source_reference: StrictStr = Field(min_length=1, max_length=256)
    assessment: TriageAssessmentView
    evaluation_snapshot: TriageEvaluationSnapshot


class ScopedNegotiationResult(IntegrationModel):
    status: Literal['READY', 'UNKNOWN', 'CONFLICT']
    evaluation_at: AwareDatetime
    handling_tier: HandlingTier | None = None
    assessment_snapshot: str
    assessment_digest: str
    canonical_snapshot: str
    canonical_digest: str
    upstream_snapshot: str
    upstream_digest: str
    findings: tuple[IntegrationFinding, ...]

    @model_validator(mode='after')
    def integrity(self):
        for name in ('assessment', 'canonical', 'upstream'):
            raw = getattr(self, name + '_snapshot')
            restored = restore_snapshot(raw)
            if snapshot_json(restored) != raw or snapshot_digest(restored) != getattr(self, name + '_digest'):
                raise ValueError('negotiation snapshot integrity mismatch')
        response = self.assessment
        if response.assessment_timestamp != self.evaluation_at:
            raise ValueError('negotiation evaluation timestamp mismatch')
        if self.status != 'READY' and (
            self.handling_tier is not None or response.offer_range.status == 'AVAILABLE'
            or response.initial_offer_recommendation.recommended_amount is not None
            or response.concession_assessment is not None
        ):
            raise ValueError('blocked negotiation contains actionable recommendations')
        return self

    @property
    def assessment(self):
        return NegotiationAssessmentResponse.model_validate(restore_snapshot(self.assessment_snapshot))
