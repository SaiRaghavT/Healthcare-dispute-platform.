"""Additive controlled execution contracts; no authentication material in graph state."""
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, model_validator

from .agents.py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from .agents.py07_eligibility_pathway.pathway_schemas import PathwayScreeningResult
from .py07_api_schemas import AssessmentResponse, ReviewResponse


class PY07ExecutionMode(StrEnum):
    LEGACY_COMPATIBLE = "LEGACY_COMPATIBLE"
    GOVERNED = "GOVERNED"


class PersistedPY07Execution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment: AssessmentResponse
    review: ReviewResponse

    @model_validator(mode="after")
    def matching_snapshots(self):
        a, r = self.assessment, self.review
        if (a.assessment_id != r.assessment_id or a.dispute_id != r.dispute_id
                or r.package.assessment.digest != a.assessment_digest):
            raise ValueError("assessment and review snapshots do not match")
        return self


class PY07ExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: PY07ExecutionMode
    eligibility: EligibilityAssessmentResponse
    candidate_pathways: PathwayScreeningResult | None = None
    persisted: PersistedPY07Execution | None = None

    @model_validator(mode="after")
    def valid_mode(self):
        if self.mode == PY07ExecutionMode.GOVERNED:
            if (self.persisted is None or self.eligibility != self.persisted.assessment.eligibility
                    or self.candidate_pathways != self.persisted.assessment.candidate_pathways):
                raise ValueError("governed execution requires matching persisted snapshots")
        elif self.persisted is not None or self.candidate_pathways is not None:
            raise ValueError("legacy execution cannot claim governed persistence")
        return self
