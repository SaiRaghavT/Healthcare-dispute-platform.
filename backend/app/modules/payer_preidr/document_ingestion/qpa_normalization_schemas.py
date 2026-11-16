"""Typed outcomes for normalizing Stage 3 QPA field candidates."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .qpa_extraction_schemas import (
    ExtractionProcessingStatus,
    ExtractionReviewStatus,
    QPAFieldIdentificationResult,
    QPAIdentifiedFieldName,
    TextLocation,
    DocumentReference,
)


class NormalizationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class QPAAmountNormalizationRules(NormalizationSchema):
    """Explicit separator conventions; unset separators are never inferred."""

    decimal_separator: Literal[".", ","] | None = None
    grouping_separator: Literal[".", ","] | None = None
    rule_version: str = Field(default="qpa-amount-normalization-v1", min_length=1, max_length=64)

    @field_validator("rule_version")
    @classmethod
    def version_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("rule_version must not be blank")
        return value

    @model_validator(mode="after")
    def separators_must_be_distinct(self):
        if (
            self.decimal_separator is not None
            and self.grouping_separator is not None
            and self.decimal_separator == self.grouping_separator
        ):
            raise ValueError("decimal and grouping separators must differ")
        return self


NormalizationStatus = Literal[
    "normalized", "unchanged", "ambiguous", "unsupported", "missing"
]
FieldNormalizationStatus = Literal[
    "normalized", "unchanged", "partial", "ambiguous", "conflict", "unsupported", "missing"
]


class NormalizedFieldCandidate(NormalizationSchema):
    """One-to-one normalized record retaining its original Stage 3 candidate."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    field_name: QPAIdentifiedFieldName
    candidate_index: int = Field(ge=0)
    raw_value: str
    normalized_value: Decimal | str | None = None
    normalization_status: NormalizationStatus
    normalization_rule_version: str | None = None
    source_document: DocumentReference
    page_number: int = Field(ge=1)
    extraction_method: Literal["pdf_text", "ocr"]
    text_location: TextLocation
    review_required: bool = False
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_normalized_value_and_provenance(self):
        if self.text_location.page_number != self.page_number:
            raise ValueError("text_location page_number must match candidate page_number")
        if self.text_location.start_offset is None or self.text_location.end_offset is None:
            raise ValueError("candidate provenance requires start and end offsets")
        if self.text_location.end_offset - self.text_location.start_offset != len(self.raw_value):
            raise ValueError("text_location offsets must span the exact raw value")
        if self.normalization_status in {"normalized", "unchanged"} and self.normalized_value is None:
            raise ValueError("successful normalization requires normalized_value")
        if self.normalization_status in {"ambiguous", "unsupported", "missing"} and self.normalized_value is not None:
            raise ValueError("inconclusive normalization cannot include normalized_value")
        if self.normalization_status in {"ambiguous", "unsupported"} and not self.review_required:
            raise ValueError("ambiguous and unsupported values require review")
        return self


class NormalizedFieldResult(NormalizationSchema):
    """Normalization outcomes for all candidates of one Stage 3 field."""

    field_name: QPAIdentifiedFieldName
    identification_status: Literal["not_found", "identified", "ambiguous", "conflict"]
    normalization_status: FieldNormalizationStatus
    candidates: list[NormalizedFieldCandidate] = Field(default_factory=list)
    review_required: bool = False
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_candidate_mapping(self):
        if any(candidate.field_name != self.field_name for candidate in self.candidates):
            raise ValueError("candidate field_name must match field result")
        if [candidate.candidate_index for candidate in self.candidates] != list(range(len(self.candidates))):
            raise ValueError("candidate indexes must preserve zero-based input order")
        if self.identification_status == "not_found":
            if self.candidates or self.normalization_status != "missing":
                raise ValueError("not_found fields must have no candidates and be missing")
        elif not self.candidates:
            raise ValueError("identified fields must retain all input candidates")
        if self.identification_status == "conflict" and self.normalization_status != "conflict":
            raise ValueError("Stage 3 conflict status must be preserved")
        if self.identification_status == "ambiguous" and self.normalization_status != "ambiguous":
            raise ValueError("Stage 3 ambiguous status must be preserved")
        return self


class QPAFieldNormalizationResult(NormalizationSchema):
    """Stage 4 result retaining the complete Stage 3 input and its provenance."""

    identification: QPAFieldIdentificationResult
    fields: list[NormalizedFieldResult]
    processing_status: ExtractionProcessingStatus
    review_status: ExtractionReviewStatus
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def preserve_stage3_status_and_review(self):
        if self.processing_status != self.identification.processing_status:
            raise ValueError("processing_status must preserve the Stage 3 result")
        if self.identification.review_status == "required" and self.review_status != "required":
            raise ValueError("Stage 3 review requirement must be preserved")
        return self
