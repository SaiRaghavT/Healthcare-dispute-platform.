"""Additive server-side scope and typed upstream contracts, never HTTP authority."""
from datetime import date, datetime
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator, model_validator

from ...py07_api_schemas import AssessmentResponse
from ...py08_api_schemas import DeadlineAssessmentView
from ..py07_eligibility_pathway.governance_schemas import snapshot_digest, restore_snapshot
from .schemas import BatchAssessmentResponse, MAX_REQUEST_LINE_ITEMS, validate_identifier


class IntegrationModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, from_attributes=True)


def aware(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('an aware trusted clock is required')
    return value


class CanonicalLineScope(IntegrationModel):
    claim_id: UUID
    line_id: UUID
    negotiation_cycle_id: StrictStr | None = None

    @field_validator('negotiation_cycle_id')
    @classmethod
    def cycle_identifier(cls, value):
        return validate_identifier(value) if value is not None else None


class CanonicalBatchScope(IntegrationModel):
    dispute_id: UUID
    lines: tuple[CanonicalLineScope, ...] = Field(min_length=1, max_length=MAX_REQUEST_LINE_ITEMS)

    @model_validator(mode='after')
    def unique_lines(self):
        if len({line.line_id for line in self.lines}) != len(self.lines):
            raise ValueError('duplicate canonical selections')
        return self


class CanonicalDisputeRecord(IntegrationModel):
    dispute_id: UUID
    workflow_side: StrictStr
    organization_type: StrictStr
    source_system: StrictStr | None = None


class CanonicalClaimRecord(IntegrationModel):
    dispute_claim_id: UUID
    dispute_id: UUID
    claim_number: StrictStr
    source_system: StrictStr | None = None


class CanonicalLineRecord(IntegrationModel):
    line_item_id: UUID
    dispute_claim_id: UUID
    dispute_id: UUID
    service_date: date | None = None
    service_code: StrictStr | None = None
    service_code_system: StrictStr | None = None
    source_system: StrictStr | None = None

    @field_validator('service_date', mode='before')
    @classmethod
    def canonical_date_only(cls, value):
        if value is None or type(value) is date:
            return value
        if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return date.fromisoformat(value)
        raise ValueError('canonical service dates must be date-only facts')


class CanonicalBatchRecords(IntegrationModel):
    disputes: tuple[CanonicalDisputeRecord, ...] = Field(default=(), max_length=400)
    claims: tuple[CanonicalClaimRecord, ...] = Field(default=(), max_length=400)
    lines: tuple[CanonicalLineRecord, ...] = Field(default=(), max_length=400)


class IntegrationFinding(IntegrationModel):
    source: Literal['canonical', 'PY-07', 'PY-08', 'integration']
    component: str
    status: Literal['READY', 'UNKNOWN', 'CONFLICT', 'FAIL', 'REVIEW']
    code: str
    line_id: UUID | None = None
    references: tuple[str, ...] = ()


class PY07BatchContext(IntegrationModel):
    contract_version: Literal['py07-assessment-v1']
    source_reference: StrictStr = Field(min_length=1, max_length=256)
    assessment: AssessmentResponse

    _source = field_validator('source_reference')(validate_identifier)


class PY08BatchContext(IntegrationModel):
    contract_version: Literal['py08-assessment-v1']
    source_reference: StrictStr = Field(min_length=1, max_length=256)
    assessment: DeadlineAssessmentView

    _source = field_validator('source_reference')(validate_identifier)


class UpstreamPin(IntegrationModel):
    """Authenticated provider assertions must be supplied by the server caller."""
    source: Literal['PY-07', 'PY-08']
    contract_version: Literal['py07-assessment-v1', 'py08-assessment-v1']
    claim_id: UUID
    line_id: UUID
    negotiation_cycle_id: StrictStr | None = None
    assessment_id: UUID
    payload_digest: str = Field(pattern=r'^[0-9a-f]{64}$')
    ruleset_version: StrictStr = Field(min_length=1)
    pathway_version: StrictStr | None = None
    valid_until: datetime
    verified_evidence_references: frozenset[StrictStr] = frozenset()

    _valid_until = field_validator('valid_until')(aware)

    @field_validator('ruleset_version', 'pathway_version', 'negotiation_cycle_id')
    @classmethod
    def explicit_versions(cls, value):
        return validate_identifier(value) if value is not None else None

    @field_validator('verified_evidence_references')
    @classmethod
    def nonblank_evidence(cls, values):
        if any(not value.strip() for value in values):
            raise ValueError('evidence references must be explicit nonblank identities')
        return values


class TrustedBatchContext(IntegrationModel):
    scope: CanonicalBatchScope
    evaluation_at: datetime
    pins: tuple[UpstreamPin, ...] = Field(default=(), max_length=MAX_REQUEST_LINE_ITEMS*2)

    _evaluation_at = field_validator('evaluation_at')(aware)


class UpstreamEvaluation(IntegrationModel):
    request_digest: str
    config_digest: str
    findings: tuple[IntegrationFinding, ...]
    snapshot: str


class ScopedBatchResult(IntegrationModel):
    status: Literal['READY', 'UNKNOWN', 'CONFLICT']
    assessment_snapshot: str
    assessment_digest: str
    canonical_snapshot: str
    canonical_digest: str
    upstream_snapshot: str
    upstream_digest: str
    findings: tuple[IntegrationFinding, ...]

    @model_validator(mode='after')
    def retained_integrity(self):
        for name in ('assessment', 'canonical', 'upstream'):
            if snapshot_digest(restore_snapshot(getattr(self, name+'_snapshot'))) != getattr(self, name+'_digest'):
                raise ValueError('integration snapshot digest mismatch')
        return self

    @property
    def assessment(self):
        return BatchAssessmentResponse.model_validate(restore_snapshot(self.assessment_snapshot))
