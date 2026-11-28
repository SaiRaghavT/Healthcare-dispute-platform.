from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


A14_METHODOLOGY_VERSION = "a14-cohort-v1"


class PayerModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PayerCohortRequest(PayerModel):
    payer_organization_id: UUID
    claim_ids: tuple[UUID, ...] = Field(min_length=1, max_length=500)
    service_date_from: date
    service_date_through: date

    @model_validator(mode="after")
    def validate_cohort(self) -> "PayerCohortRequest":
        if self.service_date_from > self.service_date_through:
            raise ValueError("The service-date window is reversed.")
        if len(set(self.claim_ids)) != len(self.claim_ids):
            raise ValueError("Each cohort claim must appear only once.")
        return self


class AssessmentSource(PayerModel):
    claim_id: UUID
    claim_version: int
    assessment_id: UUID
    assessment_created_at: datetime
    rule_or_model_version: str


class RemittanceCodeFrequency(PayerModel):
    code_type: Literal["CARC", "RARC"]
    code: str
    claim_count: int
    claim_ids: tuple[UUID, ...]
    fraction_of_assessed_claims: Decimal


class PayerCohortProfile(PayerModel):
    methodology_version: Literal["a14-cohort-v1"] = A14_METHODOLOGY_VERSION
    organization_id: UUID
    payer_organization_id: UUID
    service_date_from: date
    service_date_through: date
    requested_claim_count: int
    in_scope_claim_count: int
    assessed_claim_count: int
    assessed_claims_with_reported_codes: int
    claims_flagged_for_downcoding: int
    downcoding_flag_fraction: Decimal | None
    code_frequencies: tuple[RemittanceCodeFrequency, ...]
    assessment_sources: tuple[AssessmentSource, ...]


class RevisePayerCohort(PayerCohortRequest):
    expected_version: int = Field(ge=1)


class SavedPayerProfile(PayerModel):
    schema_version: Literal["1.0"] = "1.0"
    profile_id: UUID
    version: int
    created_by: UUID
    created_at: datetime
    cohort: PayerCohortRequest
    result: PayerCohortProfile


class PayerProfileReference(PayerModel):
    profile_id: UUID
    version: int = Field(ge=1)


class ComparePayerProfiles(PayerModel):
    baseline: PayerProfileReference
    comparison: PayerProfileReference


class CohortCoverage(PayerModel):
    reference: PayerProfileReference
    service_date_from: date
    service_date_through: date
    requested_claim_count: int
    in_scope_claim_count: int
    assessed_claim_count: int


class CohortRateChange(PayerModel):
    baseline_claim_count: int
    comparison_claim_count: int
    baseline_fraction: Decimal | None
    comparison_fraction: Decimal | None
    percentage_point_change: Decimal | None


class RemittanceCodeChange(CohortRateChange):
    code_type: Literal["CARC", "RARC"]
    code: str


class PayerProfileComparison(PayerModel):
    methodology_version: Literal["a14-cohort-v1"] = A14_METHODOLOGY_VERSION
    payer_organization_id: UUID
    baseline: CohortCoverage
    comparison: CohortCoverage
    shared_assessed_claim_count: int
    downcoding: CohortRateChange
    remittance_codes: tuple[RemittanceCodeChange, ...]


class PayerMethodologySource(PayerModel):
    title: str
    url: HttpUrl


class PayerMethodology(PayerModel):
    version: Literal["a14-cohort-v1"] = A14_METHODOLOGY_VERSION
    sources_reviewed_on: date
    cohort_unit: Literal["claim"] = "claim"
    rate_denominator: Literal["claims_with_a04_assessment"] = "claims_with_a04_assessment"
    cohort_interpretation: str
    remittance_interpretation: str
    cms_idr_data_scope: str
    sources: tuple[PayerMethodologySource, ...]
