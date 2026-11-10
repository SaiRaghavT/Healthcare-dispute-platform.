from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.schemas.claim import (
    FHIRClaimInput,
    NormalizedClaimLine,
)
from backend.app.modules.provider_preidr.schemas.validation import (
    BusinessValidationResult,
    ResolvedClaimReferences,
    DuplicateDetectionResult,
)


class ClaimIntakeRequest(BaseModel):
    """API envelope for an incoming FHIR Claim."""

    model_config = ConfigDict(extra="forbid")

    source_system: str = Field(min_length=1, max_length=80)
    claim: FHIRClaimInput


class NormalizedClaimResponse(BaseModel):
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
    date_of_service: date | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: str | None = None
    intake_status: str
    linked_dispute_claim_id: UUID | None = None
    linked_dispute_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ClaimIntakeDetailResponse(ClaimIntakeSummaryResponse):
    validation_result: dict[str, Any] | None = None
    duplicate_result: dict[str, Any] | None = None
    lines: list[ClaimIntakeLineResponse] = Field(default_factory=list)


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
    dispute_claim_id: UUID | None = None
    message: str | None = None
