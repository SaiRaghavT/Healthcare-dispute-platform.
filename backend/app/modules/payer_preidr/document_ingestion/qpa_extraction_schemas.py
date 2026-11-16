"""Pydantic contracts for optional QPA document extraction provenance."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ExtractionSchema(BaseModel):
    """Strict base contract for document extraction models."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DocumentReference(ExtractionSchema):
    """Reference to a source document; document bytes are held elsewhere."""

    document_id: str = Field(min_length=1)
    filename: str | None = None
    media_type: str | None = None

    @field_validator("document_id", "filename", "media_type")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class TextLocation(ExtractionSchema):
    """Location of extracted text on a page, using zero-based coordinates."""

    page_number: int = Field(ge=1)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    bounding_box: tuple[float, float, float, float] | None = None

    @field_validator("bounding_box")
    @classmethod
    def validate_bounding_box(
        cls, value: tuple[float, float, float, float] | None
    ) -> tuple[float, float, float, float] | None:
        if value is not None:
            x0, y0, x1, y1 = value
            if x1 < x0 or y1 < y0:
                raise ValueError("bounding_box coordinates must be ordered")
        return value

    @field_validator("end_offset")
    @classmethod
    def end_must_follow_start(cls, value: int | None, info):
        start = info.data.get("start_offset")
        if value is not None and start is not None and value < start:
            raise ValueError("end_offset must be greater than or equal to start_offset")
        return value


class PageExtraction(ExtractionSchema):
    """Text and provenance extracted from one source-document page."""

    source_document: DocumentReference
    page_number: int = Field(ge=1)
    extraction_method: Literal["pdf_text", "ocr"]
    text: str
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    text_location: TextLocation | None = None
    warnings: list[str] = Field(default_factory=list)

    @field_validator("warnings")
    @classmethod
    def normalize_warnings(cls, values: list[str]) -> list[str]:
        return [value.strip() for value in values if value.strip()]


class QPAFieldCandidate(ExtractionSchema):
    """Unverified QPA field candidate with source and extraction provenance."""

    source_document: DocumentReference
    page_number: int = Field(ge=1)
    text_location: TextLocation
    raw_value: str = Field(min_length=1)
    currency: str | None = None
    source: str | None = None
    methodology: str | None = None
    methodology_version: str | None = None
    extraction_method: Literal["pdf_text", "ocr"]
    confidence: float = Field(ge=0.0, le=1.0)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("raw_value")
    @classmethod
    def raw_value_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("raw_value must not be blank")
        return value

    @field_validator("currency", "source", "methodology", "methodology_version")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("warnings")
    @classmethod
    def normalize_warnings(cls, values: list[str]) -> list[str]:
        return [value.strip() for value in values if value.strip()]

    @field_validator("text_location")
    @classmethod
    def location_page_must_match(cls, value: TextLocation, info) -> TextLocation:
        page_number = info.data.get("page_number")
        if page_number is not None and value.page_number != page_number:
            raise ValueError("text_location page_number must match candidate page_number")
        return value


ExtractionProcessingStatus = Literal["pending", "completed", "partial", "failed"]
ExtractionReviewStatus = Literal["not_required", "required", "completed"]


class QPAExtractionResult(ExtractionSchema):
    """Document-extraction outcome, independent of PY-05 validation status."""

    source_documents: list[DocumentReference] = Field(min_length=1)
    pages: list[PageExtraction] = Field(default_factory=list)
    candidates: list[QPAFieldCandidate] = Field(default_factory=list)
    processing_status: ExtractionProcessingStatus
    review_status: ExtractionReviewStatus
    warnings: list[str] = Field(default_factory=list)

    @field_validator("warnings")
    @classmethod
    def normalize_warnings(cls, values: list[str]) -> list[str]:
        return [value.strip() for value in values if value.strip()]


class QPAIngestionResult(ExtractionSchema):
    """Ingestion status plus extraction output and optional downstream validation."""

    extraction: QPAExtractionResult
    processing_status: ExtractionProcessingStatus
    review_status: ExtractionReviewStatus


QPAIdentifiedFieldName = Literal[
    "qpa_amount",
    "currency",
    "source",
    "methodology",
    "methodology_version",
]
QPAFieldIdentificationStatus = Literal["not_found", "identified", "ambiguous", "conflict"]


class QPAIdentifiedFieldCandidate(ExtractionSchema):
    """Raw Stage 3 text match with character-offset provenance; never a validated value."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    field_name: QPAIdentifiedFieldName
    source_document: DocumentReference
    page_number: int = Field(ge=1)
    text_location: TextLocation
    raw_value: str = Field(min_length=1)
    extraction_method: Literal["pdf_text", "ocr"]
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("raw_value")
    @classmethod
    def raw_value_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("raw_value must not be blank")
        return value

    @model_validator(mode="after")
    def location_must_match_candidate(self):
        if self.text_location.page_number != self.page_number:
            raise ValueError("text_location page_number must match candidate page_number")
        start = self.text_location.start_offset
        end = self.text_location.end_offset
        if start is not None and end is not None and end - start != len(self.raw_value):
            raise ValueError("text_location offsets must span the raw candidate value")
        return self


class QPAIdentifiedField(ExtractionSchema):
    """All raw matches for one field and their identification/review status."""

    field_name: QPAIdentifiedFieldName
    status: QPAFieldIdentificationStatus
    candidates: list[QPAIdentifiedFieldCandidate] = Field(default_factory=list)
    review_required: bool = False
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_status_and_candidates(self):
        if any(candidate.field_name != self.field_name for candidate in self.candidates):
            raise ValueError("candidate field_name must match identified field")
        if self.status == "not_found" and self.candidates:
            raise ValueError("not_found fields cannot contain candidates")
        if self.status == "identified" and len(self.candidates) != 1:
            raise ValueError("identified fields must contain exactly one candidate")
        if self.status in {"ambiguous", "conflict"} and len(self.candidates) < 2:
            raise ValueError("ambiguous and conflict fields require multiple candidates")
        if self.status == "ambiguous" and len({item.raw_value for item in self.candidates}) != 1:
            raise ValueError("ambiguous candidates must have identical raw values")
        if self.status == "conflict" and len({item.raw_value for item in self.candidates}) == 1:
            raise ValueError("conflicting candidates must have different raw values")
        if self.status in {"ambiguous", "conflict"} and not self.review_required:
            raise ValueError("ambiguous and conflict fields require human review")
        return self


class QPAFieldIdentificationResult(ExtractionSchema):
    """Stage 3 result, retaining the original extraction independently."""

    extraction: QPAExtractionResult
    fields: list[QPAIdentifiedField]
    processing_status: ExtractionProcessingStatus
    review_status: ExtractionReviewStatus
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def preserve_extraction_status_and_review(self):
        if self.processing_status != self.extraction.processing_status:
            raise ValueError("processing_status must preserve the extraction status")
        if self.extraction.review_status == "required" and self.review_status != "required":
            raise ValueError("extraction review requirement must be preserved")
        return self
