"""HTTP bodies contain assertions/commands, never trusted authorization or rule bundles."""
from typing import Any
from uuid import UUID
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

from .agents.py07_eligibility_pathway.fact_schemas import FACT_TYPES, EvidenceLink, PreparationReport
from .agents.py07_eligibility_pathway.pathway_schemas import PathwayScreeningResult
from .agents.py07_eligibility_pathway.review_schemas import (
    Digest, PY07HumanReviewPackage, ReviewAction, ReviewDisposition, ReviewIdentifier, ReviewerObservation,
)
from .agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse, FactAvailability


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SubmittedFact(APIModel):
    fact_path: StrictStr
    raw_value: Any = None
    availability: FactAvailability = FactAvailability.AVAILABLE
    competing_raw_values: tuple[Any, ...] = ()
    evidence: tuple[EvidenceLink, ...] = ()
    reason: StrictStr | None = None

    @field_validator("fact_path")
    @classmethod
    def known_path(cls, value):
        if value not in FACT_TYPES:
            raise ValueError("unsupported fact path")
        return value


class ExecuteAssessmentBody(APIModel):
    dispute_claim_id: UUID | None = None
    line_item_id: UUID | None = None
    observations: tuple[SubmittedFact, ...] = ()
    correlation_id: ReviewIdentifier | None = Field(default=None, max_length=180)


class CreateReviewBody(APIModel):
    pass


class TransitionReviewBody(APIModel):
    expected_revision: StrictInt = Field(ge=0)
    expected_package_digest: Digest
    assessment_digest: Digest
    action: ReviewAction
    disposition: ReviewDisposition | None = None
    rationale: ReviewIdentifier
    evidence_references: tuple[ReviewIdentifier, ...] = ()
    observations: tuple[ReviewerObservation, ...] = ()


class AssessmentResponse(APIModel):
    assessment_id: UUID
    dispute_id: UUID
    dispute_claim_id: UUID | None = None
    line_item_id: UUID | None = None
    assessment_digest: str
    created_at: datetime
    valid_until: datetime
    ruleset_version: str
    eligibility: EligibilityAssessmentResponse
    candidate_pathways: PathwayScreeningResult
    preparation: PreparationReport


class ReviewResponse(APIModel):
    review_id: UUID
    dispute_id: UUID
    assessment_id: UUID
    revision: int
    package_digest: str
    package: PY07HumanReviewPackage
