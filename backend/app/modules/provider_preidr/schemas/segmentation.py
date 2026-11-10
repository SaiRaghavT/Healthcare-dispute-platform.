from decimal import Decimal
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

ClaimSegment = Literal[
    "HIGH_DOLLAR_SURGICAL",
    "MULTI_LINE_DIAGNOSTIC",
    "EMERGENCY_E_AND_M",
    "ROUTINE_OUTPATIENT",
    "OTHER",
]


class SegmentLineInput(BaseModel):
    """Line-level input for claim segmentation."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    service_code: str | None = None
    place_of_service: str | None = None
    billed_amount: Decimal | None = None


class ClaimSegmentationInput(BaseModel):
    """Claim-level payload for segmentation."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1)
    billed_amount: Decimal | None = None
    lines: list[SegmentLineInput] = Field(default_factory=list)


class ClaimSegmentationResult(BaseModel):
    """Explainable result of claim segmentation."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    assigned_segment: ClaimSegment
    confidence: float = Field(ge=0.0, le=1.0)
    matched_rules: list[str] = Field(default_factory=list)
    segment_rationale: str
    line_count: int = Field(ge=0)
    primary_service_code: str | None = None
    primary_place_of_service: str | None = None
    model_version: str

