"""Stage 6 summary retaining the existing evidence and core PY-05 contracts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..qpa_schemas import PY05GraphError, QPAFinding, QPAValidationOutput
from .qpa_evidence_assessment_schemas import QPAEvidenceAssessmentResult


class QPAResultAssembly(BaseModel):
    """Data-quality summary; original statuses and lineage remain in the inputs.

    There is deliberately no selected amount. A supplied core result is retained
    as upstream context, including its independently scoped validated_qpa.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    evidence_assessment: QPAEvidenceAssessmentResult | None
    qpa_validation: QPAValidationOutput | None = None
    status: Literal["pass", "fail", "unknown", "conflict"]
    findings: list[QPAFinding] = Field(default_factory=list)
    upstream_errors: list[PY05GraphError] = Field(default_factory=list)
    human_review_required: bool
    review_reasons: list[str]
    rule_version: Literal["qpa-result-assembly-v1"] = "qpa-result-assembly-v1"
    assessment_scope: Literal["data_quality_and_evidence_only"] = "data_quality_and_evidence_only"

    @model_validator(mode="after")
    def review_must_be_explained(self):
        if self.human_review_required != bool(self.review_reasons):
            raise ValueError("human_review_required must match review_reasons")
        if self.status != "pass" and not self.human_review_required:
            raise ValueError("non-pass results require human review")
        return self
