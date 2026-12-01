"""Additive server-side canonical financial records, scope, and typed upstream contracts."""
from __future__ import annotations

from datetime import date as Date, datetime
from decimal import Decimal
import re
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictStr, field_validator, model_validator

from ...py07_api_schemas import AssessmentResponse
from ...py08_api_schemas import DeadlineAssessmentView
from ...py11_api_schemas import BatchAssessmentView
from ...qpa_schemas import QPAValidationOutput
from ..py07_eligibility_pathway.governance_schemas import restore_snapshot, snapshot_digest
from .schemas import (
    FinancialAssessmentResponse,
    MAX_IDENTIFIER_LENGTH,
    _validate_currency,
    _validate_identifier,
    _validate_nonnegative_decimal,
)

MAX_SCOPE_CLAIMS = 100
MAX_SCOPE_LINES = 200
MAX_CANONICAL_ROWS = 1000


class IntegrationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("an aware trusted timestamp is required")
    return value


def _optional_decimal(value) -> Decimal | None:
    if value is None:
        return None
    return _validate_nonnegative_decimal(value, field_label="canonical amount")


def _optional_currency(value: str | None) -> str | None:
    if value is None:
        return None
    return _validate_currency(value)


def _date_only(value):
    if value is None or type(value) is Date:
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return Date.fromisoformat(value)
    raise ValueError("canonical dates must be date-only facts")


class CanonicalClaimSelection(IntegrationModel):
    claim_id: UUID
    claim_number: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    line_ids: tuple[UUID, ...] = Field(default=(), max_length=MAX_SCOPE_LINES)

    @field_validator("claim_number")
    @classmethod
    def valid_claim_number(cls, value: str) -> str:
        return _validate_identifier(value)

    @model_validator(mode="after")
    def unique_lines(self):
        if len(set(self.line_ids)) != len(self.line_ids):
            raise ValueError("duplicate line selections in claim scope")
        return self


class CanonicalFinancialScope(IntegrationModel):
    dispute_id: UUID
    claims: tuple[CanonicalClaimSelection, ...] = Field(min_length=1, max_length=MAX_SCOPE_CLAIMS)
    negotiation_cycle_id: StrictStr | None = None
    caller_organization_id: UUID | None = None

    @field_validator("negotiation_cycle_id")
    @classmethod
    def valid_cycle_id(cls, value: str | None) -> str | None:
        return _validate_identifier(value) if value is not None else None

    @model_validator(mode="after")
    def unique_selections(self):
        if len({c.claim_id for c in self.claims}) != len(self.claims):
            raise ValueError("duplicate claim selections in financial scope")
        all_lines = [line_id for c in self.claims for line_id in c.line_ids]
        if len(set(all_lines)) != len(all_lines):
            raise ValueError("duplicate line selections across claims")
        return self

    @property
    def claim_ids(self) -> set[UUID]:
        return {c.claim_id for c in self.claims}

    @property
    def line_ids(self) -> set[UUID]:
        return {line_id for c in self.claims for line_id in c.line_ids}


class CanonicalDisputeRecord(IntegrationModel):
    dispute_id: UUID
    organization_id: UUID
    opposing_organization_id: UUID | None = None
    dispute_reference: StrictStr | None = None
    dispute_type: StrictStr | None = None
    workflow_side: StrictStr
    status: StrictStr | None = None
    currency: StrictStr | None = None
    source_system: StrictStr | None = None
    organization_type: StrictStr
    opposing_organization_type: StrictStr | None = None

    _currency = field_validator("currency", mode="before")(_optional_currency)


class CanonicalClaimRecord(IntegrationModel):
    dispute_claim_id: UUID
    dispute_id: UUID
    claim_number: StrictStr
    claim_type: StrictStr | None = None
    claim_status: StrictStr | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    currency: StrictStr | None = None
    source_system: StrictStr | None = None

    _amounts = field_validator("billed_amount", "allowed_amount", "paid_amount", mode="before")(_optional_decimal)
    _currency = field_validator("currency", mode="before")(_optional_currency)


class CanonicalLineRecord(IntegrationModel):
    line_item_id: UUID
    dispute_claim_id: UUID
    dispute_id: UUID
    line_number: int = 1
    service_code: StrictStr | None = None
    service_code_system: StrictStr | None = None
    service_date: Date | None = None
    units: Decimal | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    disputed_amount: Decimal | None = None
    currency: StrictStr | None = None
    source_system: StrictStr | None = None

    _date = field_validator("service_date", mode="before")(_date_only)
    _amounts = field_validator(
        "units", "billed_amount", "allowed_amount", "paid_amount", "disputed_amount", mode="before"
    )(_optional_decimal)
    _currency = field_validator("currency", mode="before")(_optional_currency)


class CanonicalClaimAdjustmentRecord(IntegrationModel):
    adjustment_id: UUID
    dispute_claim_id: UUID
    dispute_id: UUID
    group_code: StrictStr
    reason_code: StrictStr
    adjustment_amount: Decimal
    source_system: StrictStr | None = None
    source_reference: StrictStr | None = None
    created_at: AwareDatetime | None = None

    @field_validator("adjustment_amount", mode="before")
    @classmethod
    def valid_adj_amount(cls, value) -> Decimal:
        return _validate_nonnegative_decimal(value, field_label="adjustment_amount")


class CanonicalFinancialComponentRecord(IntegrationModel):
    financial_component_id: UUID
    dispute_id: UUID
    line_item_id: UUID | None = None
    component_type: StrictStr
    amount: Decimal | None = None
    currency: StrictStr | None = None
    amount_status: StrictStr | None = None
    original_value_token: StrictStr | None = None
    source_reference: StrictStr | None = None
    effective_date: Date | None = None
    notes: StrictStr | None = None
    created_at: AwareDatetime | None = None

    _amount = field_validator("amount", mode="before")(_optional_decimal)
    _currency = field_validator("currency", mode="before")(_optional_currency)
    _effective_date = field_validator("effective_date", mode="before")(_date_only)


class CanonicalQPACalculationRecord(IntegrationModel):
    qpa_id: UUID
    line_item_id: UUID
    qpa_amount: Decimal | None = None
    qpa_year: int | None = None
    geographic_region: StrictStr | None = None
    specialty: StrictStr | None = None
    service_code: StrictStr | None = None
    methodology: StrictStr | None = None
    source_type: StrictStr | None = None
    source_reference: StrictStr | None = None
    suppression_token: StrictStr | None = None
    calculated_at: AwareDatetime | None = None

    _qpa = field_validator("qpa_amount", mode="before")(_optional_decimal)


class CanonicalQPABenchmarkMatchRecord(IntegrationModel):
    match_id: UUID
    line_item_id: UUID
    benchmark_record_id: int
    match_status: StrictStr
    benchmark_qpa: Decimal | None = None
    benchmark_qpa_raw: StrictStr | None = None
    suppression_status: StrictStr | None = None
    is_selected: bool = False
    match_score: Decimal | None = None

    _qpa = field_validator("benchmark_qpa", "match_score", mode="before")(_optional_decimal)


class CanonicalOfferRecord(IntegrationModel):
    offer_id: UUID
    dispute_id: UUID
    line_item_id: UUID | None = None
    offered_by_org_id: UUID
    offer_round: int | None = None
    offer_amount: Decimal
    currency: StrictStr | None = None
    offer_type: StrictStr
    offer_status: StrictStr | None = None
    submitted_at: AwareDatetime | None = None
    response_due_at: AwareDatetime | None = None
    visibility: StrictStr = "ORGANIZATION_PRIVATE"

    @field_validator("offer_amount", mode="before")
    @classmethod
    def valid_offer_amount(cls, value) -> Decimal:
        return _validate_nonnegative_decimal(value, field_label="offer_amount")

    _currency = field_validator("currency", mode="before")(_optional_currency)


class CanonicalOpenNegotiationRecord(IntegrationModel):
    negotiation_id: UUID
    dispute_id: UUID
    initiated_by_org_id: UUID
    notice_date: Date
    negotiation_start_date: Date
    negotiation_end_date: Date | None = None
    negotiation_status: StrictStr | None = None
    agreement_amount: Decimal | None = None
    agreement_date: Date | None = None
    evidence_document_id: UUID | None = None
    visibility: StrictStr = "ORGANIZATION_PRIVATE"

    _dates = field_validator("notice_date", "negotiation_start_date", "negotiation_end_date", "agreement_date", mode="before")(_date_only)
    _amount = field_validator("agreement_amount", mode="before")(_optional_decimal)


class CanonicalIDRSubmissionRecord(IntegrationModel):
    idr_submission_id: UUID
    dispute_id: UUID
    submitting_org_id: UUID
    certified_idr_entity: StrictStr | None = None
    federal_idr_id: StrictStr | None = None
    submission_type: StrictStr | None = None
    submission_date: Date | None = None
    selection_date: Date | None = None
    fee_status: StrictStr | None = None
    submission_status: StrictStr | None = None
    portal_reference: StrictStr | None = None

    _dates = field_validator("submission_date", "selection_date", mode="before")(_date_only)


class CanonicalIDROutcomeRecord(IntegrationModel):
    idr_outcome_id: UUID
    idr_submission_id: UUID
    selected_party: StrictStr | None = None
    determination_amount: Decimal | None = None
    currency: StrictStr | None = None
    determination_date: Date | None = None
    payment_due_date: Date | None = None
    payment_status: StrictStr | None = None
    source_reference: StrictStr | None = None

    _amount = field_validator("determination_amount", mode="before")(_optional_decimal)
    _currency = field_validator("currency", mode="before")(_optional_currency)
    _dates = field_validator("determination_date", "payment_due_date", mode="before")(_date_only)


class CanonicalDocumentRecord(IntegrationModel):
    document_id: UUID
    dispute_id: UUID | None = None
    organization_id: UUID
    visibility: StrictStr


class CanonicalFinancialRecords(IntegrationModel):
    disputes: tuple[CanonicalDisputeRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    claims: tuple[CanonicalClaimRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    lines: tuple[CanonicalLineRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    adjustments: tuple[CanonicalClaimAdjustmentRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    financial_components: tuple[CanonicalFinancialComponentRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    qpa_calculations: tuple[CanonicalQPACalculationRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    qpa_benchmark_matches: tuple[CanonicalQPABenchmarkMatchRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    offers: tuple[CanonicalOfferRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    open_negotiations: tuple[CanonicalOpenNegotiationRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    idr_submissions: tuple[CanonicalIDRSubmissionRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    idr_outcomes: tuple[CanonicalIDROutcomeRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)
    documents: tuple[CanonicalDocumentRecord, ...] = Field(default=(), max_length=MAX_CANONICAL_ROWS)


class PY05FinancialContext(IntegrationModel):
    contract_version: Literal["py05-qpa-v1"]
    source_reference: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment_id: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    dispute_id: UUID
    claim_id: UUID
    line_id: UUID | None = None
    currency: StrictStr = Field(min_length=3, max_length=3)
    observed_at: AwareDatetime
    valid_until: AwareDatetime
    output: QPAValidationOutput

    _source = field_validator("source_reference", "assessment_id")(_validate_identifier)
    _currency = field_validator("currency")(_validate_currency)
    _times = field_validator("observed_at", "valid_until")(_aware)


class PY07FinancialContext(IntegrationModel):
    contract_version: Literal["py07-assessment-v1"]
    source_reference: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment: AssessmentResponse

    _source = field_validator("source_reference")(_validate_identifier)


class PY08FinancialContext(IntegrationModel):
    contract_version: Literal["py08-assessment-v1"]
    source_reference: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment: DeadlineAssessmentView

    _source = field_validator("source_reference")(_validate_identifier)


class PY11FinancialContext(IntegrationModel):
    contract_version: Literal["py11-assessment-v1"]
    source_reference: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment: BatchAssessmentView

    _source = field_validator("source_reference")(_validate_identifier)


class UpstreamFinancialPin(IntegrationModel):
    """Server-supplied pin binding upstream assessment identity, digest, version, and evidence."""
    source: Literal["PY-05", "PY-07", "PY-08", "PY-11"]
    contract_version: Literal["py05-qpa-v1", "py07-assessment-v1", "py08-assessment-v1", "py11-assessment-v1"]
    claim_id: UUID | None = None
    line_id: UUID | None = None
    negotiation_cycle_id: StrictStr | None = None
    assessment_id: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    payload_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    ruleset_version: StrictStr = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    pathway_version: StrictStr | None = None
    valid_until: AwareDatetime
    verified_evidence_references: frozenset[StrictStr] = frozenset()

    _valid_until = field_validator("valid_until")(_aware)

    @field_validator("assessment_id", "ruleset_version", "pathway_version", "negotiation_cycle_id")
    @classmethod
    def valid_pin_identifiers(cls, value: str | None) -> str | None:
        return _validate_identifier(value) if value is not None else None

    @field_validator("verified_evidence_references")
    @classmethod
    def nonblank_evidence(cls, values: frozenset[str]) -> frozenset[str]:
        if any(not v.strip() for v in values):
            raise ValueError("evidence references must be nonblank identifiers")
        return values


class TrustedFinancialContext(IntegrationModel):
    scope: CanonicalFinancialScope
    evaluation_at: AwareDatetime
    pins: tuple[UpstreamFinancialPin, ...] = Field(default=(), max_length=MAX_SCOPE_LINES * 4)

    _evaluation_at = field_validator("evaluation_at")(_aware)


class IntegrationFinding(IntegrationModel):
    source: Literal["canonical", "PY-05", "PY-07", "PY-08", "PY-11", "integration"]
    component: str
    status: Literal["READY", "UNKNOWN", "CONFLICT", "FAIL", "REVIEW"]
    code: str
    claim_id: UUID | None = None
    line_id: UUID | None = None
    references: tuple[str, ...] = ()


class LineFinancialSummary(IntegrationModel):
    line_item_id: UUID
    dispute_claim_id: UUID
    line_number: int
    service_code: str | None = None
    currency: str | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    disputed_amount: Decimal | None = None
    qpa_amount: Decimal | None = None
    qpa_status: Literal["AVAILABLE", "SUPPRESSED", "UNAVAILABLE", "CONFLICT"]
    qpa_source_reference: str | None = None
    qpa_variance_vs_paid: Decimal | None = None
    qpa_variance_vs_billed: Decimal | None = None
    paid_pct_of_qpa: Decimal | None = None
    cost_sharing_amount: Decimal | None = None
    cost_sharing_status: Literal["AVAILABLE", "SUPPRESSED", "UNAVAILABLE", "CONFLICT"]
    source_references: tuple[str, ...] = ()


class ClaimFinancialSummary(IntegrationModel):
    dispute_claim_id: UUID
    claim_number: str
    currency: str | None = None
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    paid_amount: Decimal | None = None
    adjustment_total: Decimal | None = None
    adjustment_count: int = 0
    disputed_amount: Decimal | None = None
    cost_sharing_amount: Decimal | None = None
    lines: tuple[LineFinancialSummary, ...] = ()
    source_references: tuple[str, ...] = ()


class BatchExposureSummary(IntegrationModel):
    group_id: str
    proposal_only: Literal[True] = True
    human_review_required: bool = True
    line_item_ids: tuple[str, ...]
    currency: str | None = None
    billed_total: Decimal | None = None
    allowed_total: Decimal | None = None
    paid_total: Decimal | None = None
    disputed_total: Decimal | None = None
    qpa_total: Decimal | None = None
    cost_sharing_total: Decimal | None = None
    missing_line_metrics: tuple[str, ...] = ()
    source_references: tuple[str, ...] = ()


class QPAComparisonSummary(IntegrationModel):
    status: Literal["AVAILABLE", "UNAVAILABLE", "CONFLICT"]
    currency: str | None = None
    py05_status: str | None = None
    py05_validated_qpa: Decimal | None = None
    canonical_qpa_total: Decimal | None = None
    paid_total: Decimal | None = None
    variance_paid_minus_qpa: Decimal | None = None
    paid_as_pct_of_qpa: Decimal | None = None
    benchmark_qpa_references: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class NegotiationAndIDRSummary(IntegrationModel):
    active_cycle_status: str | None = None
    agreement_amount: Decimal | None = None
    visible_offer_count: int = 0
    latest_payer_offer: Decimal | None = None
    latest_provider_offer: Decimal | None = None
    private_records_redacted: int = 0
    idr_submissions_count: int = 0
    idr_determination_amount: Decimal | None = None
    idr_selected_party: str | None = None
    idr_payment_status: str | None = None
    currency: str | None = None
    source_references: tuple[str, ...] = ()


class UpstreamAdvisorySummary(IntegrationModel):
    py05_status: str | None = None
    py07_status: str | None = None
    py07_potential_eligibility: bool | None = None
    py08_overall_status: str | None = None
    py08_risk_flags: tuple[str, ...] = ()
    py11_overall_status: str | None = None
    py11_proposed_group_count: int = 0
    py11_human_review_required: bool | None = None


class ScopedFinancialSummary(IntegrationModel):
    reconciliation_status: Literal["READY", "UNKNOWN", "CONFLICT"]
    currency: str | None = None
    claims: tuple[ClaimFinancialSummary, ...] = ()
    qpa_comparison: QPAComparisonSummary
    batch_exposures: tuple[BatchExposureSummary, ...] = ()
    negotiation_and_idr: NegotiationAndIDRSummary
    upstream_advisory: UpstreamAdvisorySummary
    source_references: tuple[str, ...] = ()


class UpstreamEvaluation(IntegrationModel):
    request_digest: str
    config_digest: str
    findings: tuple[IntegrationFinding, ...]
    snapshot: str


class ScopedFinancialResult(IntegrationModel):
    status: Literal["READY", "UNKNOWN", "CONFLICT"]
    assessment_snapshot: str
    assessment_digest: str
    canonical_snapshot: str
    canonical_digest: str
    upstream_snapshot: str
    upstream_digest: str
    summary_snapshot: str
    summary_digest: str
    findings: tuple[IntegrationFinding, ...]

    @model_validator(mode="after")
    def retained_integrity(self):
        for name in ("assessment", "canonical", "upstream", "summary"):
            if snapshot_digest(restore_snapshot(getattr(self, name + "_snapshot"))) != getattr(self, name + "_digest"):
                raise ValueError("scoped financial snapshot digest mismatch")
        return self

    @property
    def assessment(self) -> FinancialAssessmentResponse:
        return FinancialAssessmentResponse.model_validate(restore_snapshot(self.assessment_snapshot))

    @property
    def summary(self) -> ScopedFinancialSummary:
        return ScopedFinancialSummary.model_validate(restore_snapshot(self.summary_snapshot))
