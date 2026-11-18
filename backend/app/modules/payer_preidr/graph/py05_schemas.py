"""Opt-in PDF graph contracts; existing observation-based PY-05 inputs stay intact."""

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBytes, model_validator

from ..document_ingestion import (
    DocumentReference, QPAAmountNormalizationRules, QPAExtractionResult,
    QPAFieldIdentificationResult, QPAFieldNormalizationResult,
    QPAFieldValidationResult, QPAEvidenceAssessmentResult, QPAResultAssembly,
)
from ..qpa_human_review_schemas import Identifier, QPAHumanReviewPackage
from ..qpa_schemas import PY05GraphError, QPAValidationInput, QPAValidationOutput


class PY05PDFDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_document: DocumentReference
    pdf_bytes: StrictBytes = Field(repr=False)
    password: SecretStr | None = Field(default=None, repr=False)


class PY05DocumentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessment_id: Identifier
    processing_id: Identifier | None = None
    documents: list[PY05PDFDocument] = Field(min_length=1)
    amount_rules: QPAAmountNormalizationRules = Field(default_factory=QPAAmountNormalizationRules)

    @model_validator(mode="after")
    def document_ids_must_be_unique(self):
        ids = [item.source_document.document_id for item in self.documents]
        if len(ids) != len(set(ids)):
            raise ValueError("each supplied PDF must have a unique document_id")
        return self


class PY05DocumentProcessingResult(BaseModel):
    """Typed artifacts also preserve completed stages when a later stage fails."""

    model_config = ConfigDict(extra="forbid")

    assessment_id: Identifier | None = None
    processing_id: Identifier | None = None
    claim_number: str | None = None
    qpa_input: QPAValidationInput | None = None
    core_result: QPAValidationOutput | None = None
    extraction: QPAExtractionResult | None = None
    identification: QPAFieldIdentificationResult | None = None
    normalization: QPAFieldNormalizationResult | None = None
    validation: QPAFieldValidationResult | None = None
    evidence_assessment: QPAEvidenceAssessmentResult | None = None
    assembly: QPAResultAssembly | None = None
    review_package: QPAHumanReviewPackage | None = None
    errors: list[PY05GraphError] = Field(default_factory=list)
    human_review_required: bool
