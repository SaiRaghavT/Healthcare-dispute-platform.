"""Typed outcomes for evidence quality and traceability assessment."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .qpa_extraction_schemas import QPAIdentifiedFieldName
from .qpa_field_validation_schemas import (
    QPAFieldValidationFinding,
    QPAFieldValidationResult,
)


QPAEvidenceAssessmentOutcome = Literal[
    "supported",
    "partially_supported",
    "unsupported",
    "conflicting",
    "insufficient_evidence",
    "unable_to_assess",
]


class QPAEvidenceAssessmentSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class QPAFieldEvidenceAssessment(QPAEvidenceAssessmentSchema):
    """Evidence assessment for a field in the retained validation result."""

    field_name: QPAIdentifiedFieldName
    outcome: QPAEvidenceAssessmentOutcome
    findings: list[QPAFieldValidationFinding] = Field(default_factory=list)
    review_required: bool

    @model_validator(mode="after")
    def inconclusive_outcomes_require_review(self):
        if self.outcome != "supported" and not self.review_required:
            raise ValueError("inconclusive evidence outcomes require review")
        return self


class QPAEvidenceAssessmentResult(QPAEvidenceAssessmentSchema):
    """Evidence-only assessment that retains its complete Stage 5 input."""

    validation: QPAFieldValidationResult
    fields: list[QPAFieldEvidenceAssessment]
    review_required: bool
    warnings: list[str] = Field(default_factory=list)
    assessment_scope: Literal["evidence_quality_and_traceability_only"] = (
        "evidence_quality_and_traceability_only"
    )

    @model_validator(mode="after")
    def preserve_input_fields_and_review(self):
        input_fields = self.validation.fields
        if [item.field_name for item in self.fields] != [
            item.field_name for item in input_fields
        ]:
            raise ValueError("evidence assessments must preserve input field order and names")

        review_required = (
            not input_fields
            or self.validation.review_status == "required"
            or any(item.review_required for item in self.fields)
        )
        if self.review_required != review_required:
            raise ValueError("review_required must preserve upstream and evidence review requirements")
        return self
