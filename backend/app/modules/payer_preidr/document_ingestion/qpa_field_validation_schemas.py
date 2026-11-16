"""Typed structural-validation outcomes for normalized QPA document fields."""

from decimal import Decimal, InvalidOperation
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator

from .qpa_extraction_schemas import (
    DocumentReference,
    ExtractionProcessingStatus,
    ExtractionReviewStatus,
    QPAFieldIdentificationStatus,
    QPAIdentifiedFieldName,
    TextLocation,
)
from .qpa_normalization_schemas import (
    FieldNormalizationStatus,
    NormalizationStatus,
    QPAFieldNormalizationResult,
)


QPAFieldCandidateValidationStatus = Literal[
    "structurally_valid", "invalid", "unknown", "conflict"
]
QPAFieldValidationStatus = Literal[
    "structurally_valid", "invalid", "unknown", "conflict", "not_present", "not_evaluated"
]


class QPAFieldValidationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class QPAFieldValidationFinding(QPAFieldValidationSchema):
    code: str
    message: str
    field_name: str
    candidate_index: int | None = None
    status: Literal["invalid", "unknown", "conflict"]
    source_document: DocumentReference | None = None
    page_number: int | None = None
    extraction_method: str | None = None
    text_location: TextLocation | None = None


class ValidatedQPAFieldCandidate(QPAFieldValidationSchema):
    """Stage 4 candidate copy plus Stage 5 structural result and findings."""

    field_name: str
    candidate_index: int | None
    raw_value: str | None
    normalized_value: Any = None
    normalized_value_kind: Literal["decimal", "text", "none", "other"] = "none"
    normalization_status: NormalizationStatus
    normalization_rule_version: str | None = None
    validation_status: QPAFieldCandidateValidationStatus
    source_document: DocumentReference | None = None
    page_number: int | None = None
    extraction_method: str | None = None
    text_location: TextLocation | None = None
    review_required: bool = False
    warnings: list[str] = Field(default_factory=list)
    findings: list[QPAFieldValidationFinding] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def preserve_decimal_type_across_json(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        value = data.get("normalized_value")
        kind = data.get("normalized_value_kind")
        if kind is None:
            if isinstance(value, Decimal):
                kind = "decimal"
            elif isinstance(value, str):
                kind = "text"
            elif value is None:
                kind = "none"
            else:
                kind = "other"
            data["normalized_value_kind"] = kind
        elif kind == "decimal" and isinstance(value, dict) and set(value) == {"$decimal"}:
            try:
                data["normalized_value"] = Decimal(value["$decimal"])
            except InvalidOperation:
                pass
        return data

    @field_serializer("normalized_value")
    def serialize_decimal_value(self, value):
        if isinstance(value, Decimal):
            return {"$decimal": str(value)}
        return value

    @model_validator(mode="after")
    def normalized_value_matches_kind(self):
        value = self.normalized_value
        if self.normalized_value_kind == "decimal" and not isinstance(value, Decimal):
            raise ValueError("normalized_value_kind 'decimal' requires a Decimal value")
        if self.normalized_value_kind == "text" and not isinstance(value, str):
            raise ValueError("normalized_value_kind 'text' requires a string value")
        if self.normalized_value_kind == "none" and value is not None:
            raise ValueError("normalized_value_kind 'none' requires a None value")
        if self.normalized_value_kind == "other":
            if not isinstance(value, (bool, int, float, list, dict)):
                raise ValueError("normalized_value_kind 'other' requires a supported JSON value")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("normalized_value_kind 'other' does not support non-finite floats")
        return self


class ValidatedQPAField(QPAFieldValidationSchema):
    field_name: str
    identification_status: QPAFieldIdentificationStatus
    normalization_status: FieldNormalizationStatus
    validation_status: QPAFieldValidationStatus
    candidates: list[ValidatedQPAFieldCandidate] = Field(default_factory=list)
    review_required: bool = False
    warnings: list[str] = Field(default_factory=list)
    findings: list[QPAFieldValidationFinding] = Field(default_factory=list)


class QPAFieldValidationResult(QPAFieldValidationSchema):
    normalization: QPAFieldNormalizationResult
    fields: list[ValidatedQPAField]
    findings: list[QPAFieldValidationFinding] = Field(default_factory=list)
    processing_status: ExtractionProcessingStatus
    review_status: ExtractionReviewStatus
    warnings: list[str] = Field(default_factory=list)
    rule_version: Literal["qpa-structural-validation-v1"] = "qpa-structural-validation-v1"
    validation_scope: Literal["normalization_contract_only"] = "normalization_contract_only"

    @model_validator(mode="after")
    def preserve_stage4_status_and_review(self):
        if self.processing_status != self.normalization.processing_status:
            raise ValueError("processing_status must preserve the Stage 4 result")
        if self.normalization.review_status == "required" and self.review_status != "required":
            raise ValueError("Stage 4 review requirement must be preserved")
        return self
