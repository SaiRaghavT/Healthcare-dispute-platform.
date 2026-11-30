from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from backend.app.modules.provider_preidr.schemas.a01_fhir_r4 import A01R4Fields

from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimConsistencyResult,
    ClaimFinancialAnalysis,
    RemittanceReconciliationResult,
)
from backend.app.modules.provider_preidr.schemas.anomaly import AnomalyDetectionResult
from backend.app.modules.provider_preidr.schemas.claim import (
    FHIRClaimInput,
    NormalizedClaimLine,
)
from backend.app.modules.provider_preidr.schemas.orchestration import (
    PipelineAnalysisStatus,
    SourceType,
)
from backend.app.modules.provider_preidr.schemas.segmentation import (
    ClaimSegmentationResult,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult,
    ResolvedClaimReferences,
    DuplicateDetectionResult,
)
from backend.app.modules.provider_preidr.schemas.warnings import AnalysisWarning


class ClaimIntakeRequest(BaseModel):
    """API envelope for an incoming FHIR Claim."""

    model_config = ConfigDict(extra="forbid")

    source_system: str = Field(min_length=1, max_length=80)
    claim: FHIRClaimInput


class NormalizedClaimResponse(A01R4Fields):
    """Public normalized claim representation; excludes raw FHIR payload."""

    model_config = ConfigDict(extra="forbid")

    source_system: str
    source_claim_id: str
    claim_type: str | None = None
    claim_status: str | None = None
    claim_created_date: date | None = None
    patient_reference: str | None = None
    provider_reference: str | None = None
    payer_reference: str | None = None
    claim_received_date: date | None = None
    date_of_service: date | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    lines: list[NormalizedClaimLine]


class ClaimIntakeLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    intake_line_id: UUID
    intake_id: UUID
    line_number: int
    service_code_system: str | None = None
    service_code: str | None = None
    description: str | None = None
    service_date: date | None = None
    units: Decimal | None = None
    source_net_amount: Decimal | None = None
    currency: str | None = None
    linked_dispute_line_item_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ClaimIntakeSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    intake_id: UUID
    source_system: str
    source_claim_id: str
    claim_type: str | None = None
    claim_status: str | None = None
    claim_created_date: date | None = None
    claim_received_date: datetime
    patient_id: UUID | None = None
    provider_organization_id: UUID | None = None
    payer_organization_id: UUID | None = None
    target_dispute_id: UUID | None = None
    date_of_service: date | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    intake_status: str
    a02_eligible: bool = True
    a02_ineligible_reason: str | None = None
    reference_status: str | None = None
    reference_summary: dict[str, Any] | None = None
    linked_dispute_claim_id: UUID | None = None
    linked_dispute_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ClaimIntakeDetailResponse(ClaimIntakeSummaryResponse):
    validation_result: dict[str, Any] | None = None
    duplicate_result: dict[str, Any] | None = None
    lines: list[ClaimIntakeLineResponse] = Field(default_factory=list)

    @field_validator("validation_result", mode="before")
    @classmethod
    def public_validation_only(cls, value):
        # Original request bytes/text are protected source evidence, not review
        # diagnostics. Never leak them through the legacy detail response.
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if not key.startswith("_a01_")}
        return value


class ClaimIntakeListResponse(BaseModel):
    items: list[ClaimIntakeSummaryResponse]
    total: int
    limit: int
    offset: int


class ClaimIntakeProcessingResponse(BaseModel):
    intake: ClaimIntakeDetailResponse
    normalized_claim: NormalizedClaimResponse
    business_validation: BusinessValidationResult
    reference_validation: ResolvedClaimReferences
    duplicate_detection: DuplicateDetectionResult
    canonical_claim_id: UUID | None = None


class DisputeClaimLineResponse(BaseModel):
    line_item_id: UUID
    dispute_claim_id: UUID
    dispute_id: UUID
    line_number: int
    service_code_system: str | None = None
    service_code: str | None = None
    service_description: str | None = None
    modifiers: list[str] | None = None
    place_of_service: str | None = None
    service_date: date | None = None
    units: Decimal | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    disputed_amount: Decimal | None = None
    currency: str | None = None
    fhir_item_sequence: int | None = None
    source_system: str | None = None
    created_at: datetime | None = None


class DisputeClaimResponse(BaseModel):
    dispute_claim_id: UUID
    dispute_id: UUID
    claim_number: str
    claim_type: str | None = None
    claim_status: str | None = None
    patient_reference: str | None = None
    payer_claim_identifier: str | None = None
    claim_received_date: date | None = None
    claim_created_date: date | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    fhir_claim_id: str | None = None
    source_system: str | None = None
    patient_id: UUID | None = None
    created_at: datetime | None = None
    lines: list[DisputeClaimLineResponse] = Field(default_factory=list)


class DisputeClaimListResponse(BaseModel):
    items: list[DisputeClaimResponse]
    total: int
    limit: int
    offset: int


class DisputeClaimIntakeResponse(BaseModel):
    status: str
    claim: NormalizedClaimResponse | None = None
    business_validation: BusinessValidationResult | None = None
    reference_validation: ResolvedClaimReferences | None = None
    duplicate_result: DuplicateDetectionResult | None = None
    intake_id: UUID | None = None
    dispute_claim_id: UUID | None = None
    message: str | None = None


class ClaimAnalysisResponse(BaseModel):
    """Persisted A02 claim analysis result returned by retrieval endpoints."""

    model_config = ConfigDict(extra="forbid")

    analysis_id: UUID
    source_type: SourceType
    source_id: UUID
    intake_id: UUID | None = None
    dispute_claim_id: UUID | None = None
    dispute_id: UUID | None = None
    analysis_version: int = Field(ge=1)
    is_latest: bool
    analysis_status: PipelineAnalysisStatus
    source_snapshot_hash: str
    currency_consistent: bool
    financial: ClaimFinancialAnalysis | None = None
    consistency: ClaimConsistencyResult | None = None
    remittance: RemittanceReconciliationResult | None = None
    claim_record_adjustment_comparison: RemittanceReconciliationResult | None = None
    segmentation: ClaimSegmentationResult | None = None
    anomaly: AnomalyDetectionResult | None = None
    warnings: list[str] = Field(default_factory=list)
    structured_warnings: list[AnalysisWarning] = Field(default_factory=list)
    stale_retries: int = Field(default=0, ge=0)
    deadlock_retries: int = Field(default=0, ge=0)
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ClaimAnalysisHistoryResponse(BaseModel):
    """Paginated version history for persisted A02 claim analyses."""

    model_config = ConfigDict(extra="forbid")

    source_type: SourceType
    source_id: UUID
    items: list[ClaimAnalysisResponse]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
