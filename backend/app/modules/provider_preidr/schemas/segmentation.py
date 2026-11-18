from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

ClaimSegment = Literal[
    "HIGH_DOLLAR_SURGICAL",
    "MULTI_LINE_DIAGNOSTIC",
    "EMERGENCY_E_AND_M",
    "ROUTINE_OUTPATIENT",
    "OTHER",
]

POSStatus = Literal["VALID", "MISSING", "UNSUPPORTED", "CONFLICT"]
ServiceCategory = Literal[
    "SURGICAL", "DIAGNOSTIC", "EVALUATION_MANAGEMENT", "OTHER", "MIXED", "UNKNOWN"
]
FinancialValueCategory = Literal["HIGH_DOLLAR", "NOT_HIGH_DOLLAR", "NOT_CLASSIFIED"]


class SegmentLineInput(BaseModel):
    """Line-level input for claim segmentation."""

    model_config = ConfigDict(extra="forbid")

    line_number: int = Field(ge=1)
    service_code: str | None = None
    place_of_service: str | None = None
    place_of_service_raw: str | None = None
    place_of_service_status: POSStatus | None = None
    billed_amount: Decimal | None = None


class ClaimSegmentationInput(BaseModel):
    """Claim-level payload for segmentation."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1)
    billed_amount: Decimal | None = None
    lines: list[SegmentLineInput] = Field(default_factory=list)


class ClaimSegmentationResult(BaseModel):
    """Explainable result of claim segmentation with evidence and limitations."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    assigned_segment: ClaimSegment
    confidence: float = Field(ge=0.0, le=1.0)
    matched_rules: list[str] = Field(default_factory=list)
    segment_rationale: str
    line_count: int = Field(ge=0)
    primary_service_code: str | None = None
    primary_place_of_service: str | None = None
    pos_status: POSStatus = "MISSING"
    pos_raw: str | None = None
    evidence_used: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    model_version: str
    service_category: ServiceCategory = "UNKNOWN"
    service_category_status: str = "UNMAPPED"
    taxonomy_version: str = "unapproved-empty-v1"
    mapping_provenance: list[str] = Field(default_factory=list)
    care_setting: str = "UNKNOWN"
    pos_values: list[str] = Field(default_factory=list)
    pos_raw_values: list[str] = Field(default_factory=list)
    financial_value_category: FinancialValueCategory = "NOT_CLASSIFIED"
    financial_value_threshold: Decimal | None = None
    confidence_interpretation: str = "UNCALIBRATED_HEURISTIC"
