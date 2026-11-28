
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)


# ============================================================
# BASE SCHEMA
# ============================================================

class UnderpaymentBaseSchema(BaseModel):
    """Base contract for A03 Underpayment Detection schemas."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )


# ============================================================
# ENUMS
# ============================================================

class UnderpaymentAssessmentStatus(str, Enum):
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    FAILED = "FAILED"


class UnderpaymentFindingType(str, Enum):
    POTENTIAL_UNDERPAYMENT = "POTENTIAL_UNDERPAYMENT"
    PAYMENT_VARIANCE = "PAYMENT_VARIANCE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class BenchmarkSourceType(str, Enum):
    PAYER_CONTRACT = "PAYER_CONTRACT"
    PROVIDER_CONTRACT = "PROVIDER_CONTRACT"
    CONTRACT_AMENDMENT = "CONTRACT_AMENDMENT"
    OTHER_VERIFIED_CONTRACT = "OTHER_VERIFIED_CONTRACT"


class BenchmarkVerificationStatus(str, Enum):
    VERIFIED = "VERIFIED"
    PENDING_REVIEW = "PENDING_REVIEW"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class BenchmarkReferenceType(str, Enum):
    CMS_PUF = "CMS_PUF"
    PEER_AVERAGE = "PEER_AVERAGE"
    HISTORICAL_PAYMENT = "HISTORICAL_PAYMENT"
    OTHER_REFERENCE = "OTHER_REFERENCE"


class EvidenceConfidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INSUFFICIENT = "INSUFFICIENT"


# ============================================================
# DECIMAL VALIDATION
# ============================================================

def validate_decimal_value(value: Any) -> Any:
    """
    Reject binary floating-point input.

    Financial calculations must use Decimal values or decimal strings.
    This prevents accidental precision loss from float inputs.
    """

    if isinstance(value, float):
        raise ValueError(
            "Floating-point values are not accepted for financial amounts. "
            "Use Decimal or a decimal string."
        )

    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError("Financial values must be finite.")

    return value


# ============================================================
# A02 ANALYSIS SNAPSHOT
# ============================================================

class A02LineAnalysisSnapshot(UnderpaymentBaseSchema):
    """
    Read-only representation of persisted A02 line-level analysis.

    These fields correspond to ClaimLineAnalysis.
    A03 must not recalculate these financial values.
    """

    line_analysis_id: UUID | None
    analysis_id: UUID
    line_number: int = Field(ge=1)

    currency: str | None = None

    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None

    disallowed_amount: Decimal | None = None
    disputed_amount: Decimal | None = None

    payment_ratio_billed: Decimal | None = None
    payment_ratio_allowed: Decimal | None = None

    line_details: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "billed_amount",
        "allowed_amount",
        "paid_amount",
        "disallowed_amount",
        "disputed_amount",
        "payment_ratio_billed",
        "payment_ratio_allowed",
        mode="before",
    )
    @classmethod
    def validate_financial_values(cls, value: Any) -> Any:
        return validate_decimal_value(value)


class A02AnalysisSnapshot(UnderpaymentBaseSchema):
    """
    Read-only representation of the persisted ClaimAnalysis row.

    A03 consumes this snapshot and preserves its provenance.
    """

    analysis_id: UUID
    analysis_version: int = Field(ge=1)
    is_latest: bool
    analysis_status: str

    source_snapshot: dict[str, Any]
    source_snapshot_canonical: str
    source_snapshot_hash: str = Field(
        pattern=r"^[a-fA-F0-9]{64}$"
    )

    currency: str | None = None
    currency_consistent: bool

    header_billed_amount: Decimal | None = None
    header_allowed_amount: Decimal | None = None
    header_paid_amount: Decimal | None = None

    line_total_billed_amount: Decimal | None = None
    line_total_allowed_amount: Decimal | None = None
    line_total_paid_amount: Decimal | None = None

    effective_billed_amount: Decimal | None = None
    effective_billed_source: str

    effective_allowed_amount: Decimal | None = None
    effective_allowed_source: str

    effective_paid_amount: Decimal | None = None
    effective_paid_source: str

    total_disallowed_amount: Decimal | None = None
    total_disputed_amount: Decimal | None = None

    payment_ratio_billed: Decimal | None = None
    payment_ratio_allowed: Decimal | None = None

    data_completeness: str | None = None
    consistency_status: str | None = None

    remittance_status: str | None = None
    is_remittance_reconciled: bool
    remittance_total_adjustments: Decimal | None = None
    remittance_unreconciled_delta: Decimal | None = None

    analysis_details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    lines: tuple[A02LineAnalysisSnapshot, ...] = ()

    @field_validator(
        "header_billed_amount",
        "header_allowed_amount",
        "header_paid_amount",
        "line_total_billed_amount",
        "line_total_allowed_amount",
        "line_total_paid_amount",
        "effective_billed_amount",
        "effective_allowed_amount",
        "effective_paid_amount",
        "total_disallowed_amount",
        "total_disputed_amount",
        "payment_ratio_billed",
        "payment_ratio_allowed",
        "remittance_total_adjustments",
        "remittance_unreconciled_delta",
        mode="before",
    )
    @classmethod
    def validate_financial_values(cls, value: Any) -> Any:
        return validate_decimal_value(value)

    @model_validator(mode="after")
    def validate_snapshot_integrity(self) -> A02AnalysisSnapshot:
        if self.analysis_status != "COMPLETED":
            raise ValueError(
                "A03 cannot assess an A02 analysis that is not COMPLETED."
            )

        if any(line.analysis_id != self.analysis_id for line in self.lines):
            raise ValueError(
                "Every line analysis must belong to the supplied A02 analysis."
            )

        if len({line.line_number for line in self.lines}) != len(self.lines):
            raise ValueError(
                "Duplicate line numbers are not allowed in an A02 snapshot."
            )

        return self


# ============================================================
# API DETAIL AND HISTORY RESPONSE SCHEMAS
# ============================================================

class UnderpaymentFindingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    finding_id: UUID
    assessment_id: UUID
    line_number: int | None = None
    finding_type: str
    evidence_confidence: str
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None
    currency: str | None = None
    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None
    explanation: str
    evidence_references: list[Any] = Field(default_factory=list)
    requires_human_review: bool = True
    created_at: datetime | None = None


class UnderpaymentAssessmentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    assessment_id: UUID
    analysis_id: UUID
    provider_organization_id: UUID
    assessment_version: int
    is_latest: bool
    assessment_status: str
    analysis_version: int
    source_snapshot_hash: str
    currency: str | None = None
    total_potential_underpayment: Decimal | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    summary: str
    limitations: list[Any] = Field(default_factory=list)
    reference_signals: list[Any] = Field(default_factory=list)
    assessment_details: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility_assessed: bool = False
    assessed_at: datetime
    created_at: datetime
    findings: list[UnderpaymentFindingDetailResponse] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        return self.assessment_status


class UnderpaymentAssessmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    analysis_id: UUID
    items: list[UnderpaymentAssessmentDetailResponse] = Field(default_factory=list)
    total: int = Field(ge=0)



# ============================================================
# ASSESSMENT REQUEST
# ============================================================

class UnderpaymentAssessmentRequest(UnderpaymentBaseSchema):
    """
    Explicit request to run A03 against a persisted A02 analysis.

    A03 is not automatically triggered by A02.
    """

    analysis_id: UUID


# ============================================================
# VERIFIED CONTRACT BENCHMARK
# ============================================================

class VerifiedContractBenchmark(UnderpaymentBaseSchema):
    """
    Contractual reimbursement benchmark.

    Only verified contractual evidence can support a definitive
    contractual underpayment finding.
    """

    benchmark_id: UUID
    benchmark_version: int = Field(ge=1)

    # Tenant and reviewer provenance are optional for reading legacy records.
    # Production A03 retrieval scopes by organization and requires reviewer
    # provenance before a record can be used as a verified benchmark.
    organization_id: UUID | None = None
    verified_by: UUID | None = None
    verified_at: datetime | None = None

    source_page: int | None = Field(default=None, ge=1)
    source_chunk_id: str | None = Field(default=None, max_length=256)
    source_text: str | None = None

    source_type: BenchmarkSourceType
    verification_status: BenchmarkVerificationStatus

    source_document_id: UUID
    source_document_hash: str = Field(
        pattern=r"^[a-fA-F0-9]{64}$"
    )

    payer_identifier: str
    provider_identifier: str | None = None

    service_code: str
    modifiers: tuple[str, ...] = ()

    effective_from: date
    effective_to: date | None = None

    currency: str = Field(pattern=r"^[A-Z]{3}$")

    expected_allowed_amount: Decimal
    expected_amount_basis: str

    @field_validator("expected_allowed_amount", mode="before")
    @classmethod
    def validate_expected_amount(cls, value: Any) -> Any:
        return validate_decimal_value(value)

    @model_validator(mode="after")
    def validate_benchmark(self) -> VerifiedContractBenchmark:
        if self.expected_allowed_amount < Decimal("0"):
            raise ValueError(
                "Expected contractual allowed amount cannot be negative."
            )

        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError(
                "Benchmark effective_to cannot precede effective_from."
            )

        return self


# ============================================================
# API DETAIL AND HISTORY RESPONSE SCHEMAS
# ============================================================

class UnderpaymentFindingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    finding_id: UUID
    assessment_id: UUID
    line_number: int | None = None
    finding_type: str
    evidence_confidence: str
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None
    currency: str | None = None
    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None
    explanation: str
    evidence_references: list[Any] = Field(default_factory=list)
    requires_human_review: bool = True
    created_at: datetime | None = None


class UnderpaymentAssessmentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    assessment_id: UUID
    analysis_id: UUID
    provider_organization_id: UUID
    assessment_version: int
    is_latest: bool
    assessment_status: str
    analysis_version: int
    source_snapshot_hash: str
    currency: str | None = None
    total_potential_underpayment: Decimal | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    summary: str
    limitations: list[Any] = Field(default_factory=list)
    reference_signals: list[Any] = Field(default_factory=list)
    assessment_details: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility_assessed: bool = False
    assessed_at: datetime
    created_at: datetime
    findings: list[UnderpaymentFindingDetailResponse] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        return self.assessment_status


class UnderpaymentAssessmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    analysis_id: UUID
    items: list[UnderpaymentAssessmentDetailResponse] = Field(default_factory=list)
    total: int = Field(ge=0)



# ============================================================
# NON-AUTHORITATIVE REFERENCE SIGNALS
# ============================================================

class BenchmarkReferenceSignal(UnderpaymentBaseSchema):
    """
    Non-contractual benchmark used for contextual comparison only.

    CMS PUF and peer averages are not proof of contractual underpayment.
    """

    reference_id: UUID
    reference_type: BenchmarkReferenceType

    service_code: str | None = None
    geography: str | None = None
    currency: str | None = None

    reference_amount: Decimal
    reference_period_start: date | None = None
    reference_period_end: date | None = None

    source_description: str

    is_authoritative_contractual_evidence: bool = False

    @field_validator("reference_amount", mode="before")
    @classmethod
    def validate_reference_amount(cls, value: Any) -> Any:
        return validate_decimal_value(value)

    @model_validator(mode="after")
    def enforce_non_authoritative_status(
        self,
    ) -> BenchmarkReferenceSignal:
        if self.is_authoritative_contractual_evidence:
            raise ValueError(
                "Reference signals cannot be marked as authoritative "
                "contractual evidence."
            )

        if self.reference_amount < Decimal("0"):
            raise ValueError("Reference amount cannot be negative.")

        return self


# ============================================================
# API DETAIL AND HISTORY RESPONSE SCHEMAS
# ============================================================

class UnderpaymentFindingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    finding_id: UUID
    assessment_id: UUID
    line_number: int | None = None
    finding_type: str
    evidence_confidence: str
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None
    currency: str | None = None
    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None
    explanation: str
    evidence_references: list[Any] = Field(default_factory=list)
    requires_human_review: bool = True
    created_at: datetime | None = None


class UnderpaymentAssessmentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    assessment_id: UUID
    analysis_id: UUID
    provider_organization_id: UUID
    assessment_version: int
    is_latest: bool
    assessment_status: str
    analysis_version: int
    source_snapshot_hash: str
    currency: str | None = None
    total_potential_underpayment: Decimal | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    summary: str
    limitations: list[Any] = Field(default_factory=list)
    reference_signals: list[Any] = Field(default_factory=list)
    assessment_details: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility_assessed: bool = False
    assessed_at: datetime
    created_at: datetime
    findings: list[UnderpaymentFindingDetailResponse] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        return self.assessment_status


class UnderpaymentAssessmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    analysis_id: UUID
    items: list[UnderpaymentAssessmentDetailResponse] = Field(default_factory=list)
    total: int = Field(ge=0)



# ============================================================
# UNDERPAYMENT FINDING
# ============================================================

class UnderpaymentFinding(UnderpaymentBaseSchema):
    """
    Structured A03 finding.

    Monetary comparison values must come from verified inputs.
    """

    finding_id: UUID

    finding_type: UnderpaymentFindingType
    evidence_confidence: EvidenceConfidence

    analysis_id: UUID
    analysis_version: int = Field(ge=1)
    source_snapshot_hash: str = Field(
        pattern=r"^[a-fA-F0-9]{64}$"
    )

    line_number: int | None = Field(default=None, ge=1)

    benchmark_id: UUID | None = None
    benchmark_version: int | None = Field(default=None, ge=1)

    currency: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{3}$",
    )

    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None

    explanation: str

    evidence_references: tuple[str, ...] = ()

    requires_human_review: bool = True

    @field_validator(
        "expected_allowed_amount",
        "actual_allowed_amount",
        "actual_paid_amount",
        "potential_underpayment_amount",
        mode="before",
    )
    @classmethod
    def validate_financial_values(cls, value: Any) -> Any:
        return validate_decimal_value(value)

    @model_validator(mode="after")
    def validate_finding(self) -> UnderpaymentFinding:
        if self.finding_type == UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT:
            if self.benchmark_id is None or self.benchmark_version is None:
                raise ValueError(
                    "Potential contractual underpayment findings require "
                    "a verified benchmark reference."
                )

            if (
                self.expected_allowed_amount is None
                or self.actual_allowed_amount is None
                or self.potential_underpayment_amount is None
            ):
                raise ValueError(
                    "Potential underpayment findings require expected, "
                    "actual allowed, and underpayment amounts."
                )

            if self.potential_underpayment_amount <= Decimal("0"):
                raise ValueError(
                    "Potential underpayment amount must be greater than zero."
                )

        return self


# ============================================================
# API DETAIL AND HISTORY RESPONSE SCHEMAS
# ============================================================

class UnderpaymentFindingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    finding_id: UUID
    assessment_id: UUID
    line_number: int | None = None
    finding_type: str
    evidence_confidence: str
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None
    currency: str | None = None
    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None
    explanation: str
    evidence_references: list[Any] = Field(default_factory=list)
    requires_human_review: bool = True
    created_at: datetime | None = None


class UnderpaymentAssessmentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    assessment_id: UUID
    analysis_id: UUID
    provider_organization_id: UUID
    assessment_version: int
    is_latest: bool
    assessment_status: str
    analysis_version: int
    source_snapshot_hash: str
    currency: str | None = None
    total_potential_underpayment: Decimal | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    summary: str
    limitations: list[Any] = Field(default_factory=list)
    reference_signals: list[Any] = Field(default_factory=list)
    assessment_details: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility_assessed: bool = False
    assessed_at: datetime
    created_at: datetime
    findings: list[UnderpaymentFindingDetailResponse] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        return self.assessment_status


class UnderpaymentAssessmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    analysis_id: UUID
    items: list[UnderpaymentAssessmentDetailResponse] = Field(default_factory=list)
    total: int = Field(ge=0)



# ============================================================
# ASSESSMENT RESPONSE
# ============================================================

class UnderpaymentAssessmentResponse(UnderpaymentBaseSchema):
    """
    Complete response from A03 Underpayment Detection Agent.
    """

    assessment_id: UUID

    status: UnderpaymentAssessmentStatus

    analysis_id: UUID
    analysis_version: int = Field(ge=1)
    source_snapshot_hash: str = Field(
        pattern=r"^[a-fA-F0-9]{64}$"
    )

    findings: tuple[UnderpaymentFinding, ...] = ()

    reference_signals: tuple[BenchmarkReferenceSignal, ...] = ()

    summary: str

    limitations: tuple[str, ...] = ()

    assessed_at: datetime

    federal_idr_eligibility_assessed: bool = False

    @model_validator(mode="after")
    def validate_response(self) -> UnderpaymentAssessmentResponse:
        if self.federal_idr_eligibility_assessed:
            raise ValueError(
                "A03 must not assess Federal IDR eligibility. "
                "That responsibility belongs to A05."
            )

        for finding in self.findings:
            if finding.analysis_id != self.analysis_id:
                raise ValueError(
                    "Finding analysis_id must match assessment analysis_id."
                )

            if finding.analysis_version != self.analysis_version:
                raise ValueError(
                    "Finding analysis_version must match assessment version."
                )

            if finding.source_snapshot_hash != self.source_snapshot_hash:
                raise ValueError(
                    "Finding snapshot hash must match assessment provenance."
                )

        return self


# ============================================================
# API DETAIL AND HISTORY RESPONSE SCHEMAS

# ============================================================

class UnderpaymentFindingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    finding_id: UUID
    assessment_id: UUID
    line_number: int | None = None
    finding_type: str
    evidence_confidence: str
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None
    currency: str | None = None
    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None
    explanation: str
    evidence_references: list[Any] = Field(default_factory=list)
    requires_human_review: bool = True
    created_at: datetime | None = None


class UnderpaymentAssessmentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    assessment_id: UUID
    analysis_id: UUID
    provider_organization_id: UUID
    assessment_version: int
    is_latest: bool
    assessment_status: str
    analysis_version: int
    source_snapshot_hash: str
    currency: str | None = None
    total_potential_underpayment: Decimal | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    summary: str
    limitations: list[Any] = Field(default_factory=list)
    reference_signals: list[Any] = Field(default_factory=list)
    assessment_details: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility_assessed: bool = False
    assessed_at: datetime
    created_at: datetime
    findings: list[UnderpaymentFindingDetailResponse] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        return self.assessment_status


class UnderpaymentAssessmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    analysis_id: UUID
    items: list[UnderpaymentAssessmentDetailResponse] = Field(default_factory=list)
    total: int = Field(ge=0)



# ============================================================
# API DETAIL AND HISTORY RESPONSE SCHEMAS
# ============================================================

class UnderpaymentFindingDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    finding_id: UUID
    assessment_id: UUID
    line_number: int | None = None
    finding_type: str
    evidence_confidence: str
    analysis_id: UUID
    analysis_version: int
    source_snapshot_hash: str
    benchmark_id: UUID | None = None
    benchmark_version: int | None = None
    currency: str | None = None
    expected_allowed_amount: Decimal | None = None
    actual_allowed_amount: Decimal | None = None
    actual_paid_amount: Decimal | None = None
    potential_underpayment_amount: Decimal | None = None
    explanation: str
    evidence_references: list[Any] = Field(default_factory=list)
    requires_human_review: bool = True
    created_at: datetime | None = None


class UnderpaymentAssessmentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    assessment_id: UUID
    analysis_id: UUID
    provider_organization_id: UUID
    assessment_version: int
    is_latest: bool
    assessment_status: str
    analysis_version: int
    source_snapshot_hash: str
    currency: str | None = None
    total_potential_underpayment: Decimal | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    summary: str
    limitations: list[Any] = Field(default_factory=list)
    reference_signals: list[Any] = Field(default_factory=list)
    assessment_details: dict[str, Any] = Field(default_factory=dict)
    federal_idr_eligibility_assessed: bool = False
    assessed_at: datetime
    created_at: datetime
    findings: list[UnderpaymentFindingDetailResponse] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> str:
        return self.assessment_status


class UnderpaymentAssessmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    analysis_id: UUID
    items: list[UnderpaymentAssessmentDetailResponse] = Field(default_factory=list)
    total: int = Field(ge=0)

