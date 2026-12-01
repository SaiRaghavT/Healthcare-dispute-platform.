"""Operational envelopes; trusted batching policy is never HTTP input."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .agents.py11_batching.integration_schemas import CanonicalBatchScope, CanonicalLineScope
from .agents.py11_batching.schemas import BatchAssessmentResponse

Digest = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
Identifier = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=256)]


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class AssessBatchBody(Model):
    lines: tuple[CanonicalLineScope, ...] = Field(min_length=1, max_length=200)
    correlation_id: Identifier
    expected_head_revision: int = Field(default=0, strict=True, ge=0)
    expected_head_digest: Digest | None = None

    @model_validator(mode='after')
    def valid_scope(self):
        if len({line.line_id for line in self.lines}) != len(self.lines):
            raise ValueError('duplicate line selection')
        if (self.expected_head_revision == 0) != (self.expected_head_digest is None):
            raise ValueError('head revision and digest must agree')
        return self


class BatchAssessmentView(Model):
    assessment_id: UUID
    dispute_id: UUID
    scope: CanonicalBatchScope
    scope_key: Digest
    revision: int = Field(ge=1)
    created_at: AwareDatetime
    assessment: BatchAssessmentResponse
    governance_digest: Digest
    runtime_digest: Digest
    digest: Digest


class GroupDisposition(Model):
    group_id: Identifier
    disposition: Literal['REVIEW_RECORDED', 'PROPOSAL_ACCEPTED', 'PROPOSAL_REJECTED', 'NEEDS_MORE_INFORMATION']


class ReviewTransitionBody(Model):
    expected_revision: int = Field(strict=True, ge=0)
    expected_package_digest: Digest
    assessment_digest: Digest
    action: Literal['START', 'OBSERVE', 'REQUEST_INFORMATION', 'COMPLETE', 'CANCEL']
    rationale: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=4000)]
    evidence_references: tuple[Identifier, ...] = Field(min_length=1, max_length=200)
    group_dispositions: tuple[GroupDisposition, ...] = Field(default=(), max_length=200)

    @model_validator(mode='after')
    def unique_dispositions(self):
        if len({item.group_id for item in self.group_dispositions}) != len(self.group_dispositions):
            raise ValueError('duplicate group disposition')
        return self


class BatchReviewView(Model):
    review_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    assessment_digest: Digest
    revision: int = Field(ge=0)
    state: Literal['PENDING', 'IN_REVIEW', 'NEEDS_MORE_INFORMATION', 'COMPLETED', 'CANCELLED']
    package_digest: Digest
    history: tuple[dict, ...] = ()
    is_legal_determination: Literal[False] = False
    is_submission_authorization: Literal[False] = False
