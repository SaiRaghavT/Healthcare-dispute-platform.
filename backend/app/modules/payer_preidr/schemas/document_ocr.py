from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


Confidence = Annotated[float, Field(ge=0.0, le=1.0)]


class OCRSourceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    page_number: int = Field(ge=1)
    source_snippet: str
    value: str | None = None
    source_type: Literal["MOCK_FIXTURE", "DIGITAL_TEXT"]


class OCRFieldConflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    candidates: list[OCRSourceReference] = Field(min_length=2)


class OCRCodeDescription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code_system: Literal["CARC", "RARC"]
    code: str
    description: str
    reference_source: Literal["MOCK_FIXTURE"]
    simulated: Literal[True] = True


class OCRResult(BaseModel):
    """Provider-neutral structured output for OCR and document extraction."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    document_type: str
    extraction_provider: str
    extraction_mode: Literal["DIGITAL_TEXT", "OCR", "MOCK_OCR"]
    extracted_text: str
    page_texts: list[str] = Field(default_factory=list)
    claim_id: str | None = None
    member_id: str | None = None
    provider_name: str | None = None
    service_date: date | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    adjustment_amount: Decimal | None = None
    diagnosis_codes: list[str] = Field(default_factory=list)
    procedure_codes: list[str] = Field(default_factory=list)
    carc_codes: list[str] = Field(default_factory=list)
    rarc_codes: list[str] = Field(default_factory=list)
    code_descriptions: list[OCRCodeDescription] = Field(default_factory=list)
    field_confidence: dict[str, Confidence] = Field(default_factory=dict)
    page_number: int | None = Field(default=None, ge=1)
    page_count: int | None = Field(default=None, ge=1)
    source_references: list[OCRSourceReference] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    conflicting_fields: list[OCRFieldConflict] = Field(default_factory=list)
    extraction_status: Literal["SUCCESS", "PARTIAL", "UNREADABLE"]
