from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.provider_preidr.schemas.underpayment import (
    BenchmarkSourceType,
    VerifiedContractBenchmark,
)


class ContractPricingBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ContractPricingResultStatus(str, Enum):
    CANDIDATES_FOUND = "CANDIDATES_FOUND"
    NO_CANDIDATES = "NO_CANDIDATES"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class PricingCandidateReviewStatus(str, Enum):
    PENDING_REVIEW = "PENDING_REVIEW"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    STALE = "STALE"


class PricingExtractionMethod(str, Enum):
    LLM = "LLM"
    RULE_BASED_FALLBACK = "RULE_BASED_FALLBACK"


class ClaimLinePricingMatchStatus(str, Enum):
    POSSIBLE_CODE_MATCH = "POSSIBLE_CODE_MATCH"
    NO_EXPLICIT_CODE_MATCH = "NO_EXPLICIT_CODE_MATCH"
    NO_CONTRACT_CANDIDATES = "NO_CONTRACT_CANDIDATES"
    INSUFFICIENT_LINE_DATA = "INSUFFICIENT_LINE_DATA"


class ContractPricingRequest(ContractPricingBase):
    dispute_id: UUID


class PricingTermCandidate(ContractPricingBase):
    """Literal pricing-related contract text; never a verified rate."""

    document_id: UUID
    file_name: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    chunk_id: str | None = None
    chunk_index: int | None = Field(default=None, ge=0)
    term_kind: str = Field(min_length=1, max_length=50)
    candidate_value: str | None = None
    source_text: str = Field(min_length=1, max_length=1200)
    requires_human_review: bool = True
    candidate_id: UUID | None = None
    review_status: PricingCandidateReviewStatus | None = None
    extraction_method: PricingExtractionMethod = PricingExtractionMethod.RULE_BASED_FALLBACK
    extraction_confidence: float | None = Field(default=None, ge=0, le=1)
    extraction_provider: str | None = None
    extraction_model: str | None = None
    extraction_prompt_version: str | None = None


class PricingExtractionSummary(ContractPricingBase):
    ai_used: bool = False
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    fallback_used: bool = False
    fallback_reasons: list[str] = Field(default_factory=list)


class ContractDocumentAssessment(ContractPricingBase):
    """Visible A09 classification context for a document considered by A11."""

    document_id: UUID
    file_name: str | None = None
    stored_document_type: str | None = None
    classifier_document_type: str | None = None
    classifier_method: str | None = None
    classifier_confidence: float | None = Field(default=None, ge=0, le=1)
    classifier_requires_review: bool | None = None
    is_contract_candidate: bool
    classification_conflict: bool = False
    review_recommended: bool = True


class ClaimLinePricingReview(ContractPricingBase):
    """A claim line and any contract passages mentioning its exact code."""

    line_item_id: UUID
    dispute_claim_id: UUID
    line_number: int = Field(ge=1)
    service_code_system: str | None = None
    service_code: str | None = None
    service_description: str | None = None
    service_date: date | None = None
    place_of_service: str | None = None
    units: Decimal | None = None
    currency: str | None = None
    status: ClaimLinePricingMatchStatus
    matched_terms: list[PricingTermCandidate] = Field(default_factory=list)
    explanation: str
    requires_human_review: bool = True


class ContractPricingResponse(ContractPricingBase):
    dispute_id: UUID
    status: ContractPricingResultStatus
    contract_document_assessments: list[ContractDocumentAssessment] = Field(
        default_factory=list
    )
    candidates: list[PricingTermCandidate] = Field(default_factory=list)
    claim_line_reviews: list[ClaimLinePricingReview] = Field(default_factory=list)
    evaluated_document_ids: list[UUID] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    extraction: PricingExtractionSummary = Field(default_factory=PricingExtractionSummary)


class BenchmarkVerificationTerms(ContractPricingBase):
    source_type: BenchmarkSourceType
    payer_identifier: str = Field(min_length=1, max_length=255)
    provider_identifier: str | None = Field(default=None, max_length=255)
    payer_wide_applicability_confirmed: bool
    service_code: str = Field(min_length=1, max_length=50)
    modifiers: tuple[str, ...] = ()
    effective_from: date
    effective_to: date | None = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    expected_allowed_amount: Decimal = Field(ge=0)
    expected_amount_basis: str = Field(min_length=1, max_length=1000)


class BenchmarkVerificationRequest(BenchmarkVerificationTerms):
    """Human-confirmed benchmark details tied to a persisted dispute candidate."""

    dispute_id: UUID
    candidate_id: UUID


class ClaimBenchmarkVerificationRequest(BenchmarkVerificationTerms):
    candidate_id: UUID
    source_document_id: UUID
    supersedes_version: int | None = Field(default=None, ge=1)


class ClaimLineBenchmarkReadiness(ContractPricingBase):
    line_number: int | None = None
    service_code: str | None = None
    modifiers: tuple[str, ...] = ()
    status: str
    benchmark: VerifiedContractBenchmark | None = None


class ClaimPricingResponse(ContractPricingBase):
    payer_identifier: str | None = None
    candidates: list[PricingTermCandidate] = Field(default_factory=list)
    verified_benchmarks: list[VerifiedContractBenchmark] = Field(default_factory=list)
    line_benchmarks: list[ClaimLineBenchmarkReadiness] = Field(default_factory=list)
    benchmark_source_names: dict[UUID, str] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class BenchmarkVerificationResponse(ContractPricingBase):
    dispute_id: UUID
    benchmark: VerifiedContractBenchmark
    candidate: PricingTermCandidate


class PricingCandidateQueueResponse(ContractPricingBase):
    dispute_id: UUID
    candidates: list[PricingTermCandidate] = Field(default_factory=list)


class PricingCandidateReviewResponse(ContractPricingBase):
    dispute_id: UUID
    candidate: PricingTermCandidate
