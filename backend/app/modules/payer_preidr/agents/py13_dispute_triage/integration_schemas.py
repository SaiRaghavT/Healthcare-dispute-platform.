"""Opt-in server contracts. Neither pins nor provider names are credentials."""
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictStr, model_validator

from ...py12_api_schemas import FinancialAssessmentView
from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest
from ..py11_batching.integration_schemas import CanonicalClaimRecord, CanonicalLineRecord
from ..py12_financial_exposure.governance_schemas import FinancialEvaluationSnapshot
from ..py12_financial_exposure.integration_schemas import (
    CanonicalFinancialScope, CanonicalDocumentRecord,
    PY05FinancialContext, PY07FinancialContext, PY08FinancialContext, PY11FinancialContext,
)
from .schemas import TriageAssessmentResponse

Source = Literal['PY-05', 'PY-07', 'PY-08', 'PY-11', 'PY-12']
Digest = StrictStr


class IntegrationModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, str_strip_whitespace=True)


class CanonicalTriageScope(CanonicalFinancialScope):
    caller_organization_id: UUID


class CanonicalDisputeRecord(IntegrationModel):
    dispute_id: UUID
    organization_id: UUID
    organization_type: StrictStr
    owner_organization_type: StrictStr
    owner_is_active: bool
    workflow_side: StrictStr
    source_system: StrictStr | None = None


class CanonicalTriageRecords(IntegrationModel):
    disputes: tuple[CanonicalDisputeRecord, ...] = Field(default=(), max_length=200)
    claims: tuple[CanonicalClaimRecord, ...] = Field(default=(), max_length=200)
    lines: tuple[CanonicalLineRecord, ...] = Field(default=(), max_length=1000)
    documents: tuple[CanonicalDocumentRecord, ...] = Field(default=(), max_length=1000)


# Reuse the actual protected envelopes rather than inventing reduced upstream DTOs.
PY05TriageContext = PY05FinancialContext
PY07TriageContext = PY07FinancialContext
PY08TriageContext = PY08FinancialContext
PY11TriageContext = PY11FinancialContext


class PY12TriageContext(IntegrationModel):
    contract_version: Literal['py12-assessment-v1']
    source_reference: StrictStr = Field(min_length=1, max_length=256)
    assessment: FinancialAssessmentView
    evaluation_snapshot: FinancialEvaluationSnapshot


class UpstreamTriagePin(IntegrationModel):
    source: Source
    provider_reference: StrictStr = Field(min_length=1, max_length=256)
    contract_version: StrictStr = Field(min_length=1, max_length=256)
    assessment_id: StrictStr = Field(min_length=1, max_length=256)
    scope_digest: Digest = Field(pattern=r'^[0-9a-f]{64}$')
    payload_digest: Digest = Field(pattern=r'^[0-9a-f]{64}$')
    snapshot_digest: Digest = Field(pattern=r'^[0-9a-f]{64}$')
    versions: dict[StrictStr, StrictStr]
    valid_until: AwareDatetime
    verified_evidence_references: frozenset[StrictStr]


class TrustedTriageContext(IntegrationModel):
    scope: CanonicalTriageScope
    subject_reference: StrictStr = Field(min_length=1, max_length=256)
    canonical_provider_reference: StrictStr = Field(min_length=1, max_length=256)
    evaluation_at: AwareDatetime
    pins: tuple[UpstreamTriagePin, ...] = Field(default=(), max_length=100)


class ProviderVerifier(Protocol):
    def __call__(self, subject: str, source: str, provider: str, scope: CanonicalTriageScope,
                 assessment_id: str, payload_digest: str, retained_digest: str, now: datetime) -> bool: ...


class EvidenceVerifier(Protocol):
    def __call__(self, subject: str, scope: CanonicalTriageScope,
                 references: frozenset[str], now: datetime) -> bool: ...


class IntegrationFinding(IntegrationModel):
    source: str
    status: Literal['READY', 'UNKNOWN', 'CONFLICT', 'FAIL', 'REVIEW']
    code: str
    references: tuple[str, ...] = ()


class ScopedTriageResult(IntegrationModel):
    status: Literal['READY', 'UNKNOWN', 'CONFLICT']
    assessment_snapshot: str
    assessment_digest: Digest
    canonical_snapshot: str
    canonical_digest: Digest
    upstream_snapshot: str
    upstream_digest: Digest
    findings: tuple[IntegrationFinding, ...]

    @model_validator(mode='after')
    def integrity(self):
        for name in ('assessment', 'canonical', 'upstream'):
            if snapshot_digest(restore_snapshot(getattr(self, name + '_snapshot'))) != getattr(self, name + '_digest'):
                raise ValueError('scoped triage snapshot digest mismatch')
        return self

    @property
    def assessment(self):
        return TriageAssessmentResponse.model_validate(restore_snapshot(self.assessment_snapshot))
