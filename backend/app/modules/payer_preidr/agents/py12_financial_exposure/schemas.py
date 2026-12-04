"""Strict, Decimal-based PY-12 contracts."""
from __future__ import annotations

from datetime import date as Date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


MAX_PAYMENT_ENTRIES = 500
MAX_ADJUSTMENTS = 500
MAX_SCENARIOS = 100
MAX_OTHER_COSTS = 100
MAX_RULES = 100
MAX_REQUEST_BYTES = 1_000_000
MAX_REQUEST_NODES = 100_000
MAX_IDENTIFIER_LENGTH = 256
MAX_DECIMAL_DIGITS = 40

POSITIVE_ADJUSTMENT_KINDS = frozenset({"increase", "credit", "add"})
NEGATIVE_ADJUSTMENT_KINDS = frozenset({"decrease", "debit", "reversal"})
ADJUSTMENT_KINDS = POSITIVE_ADJUSTMENT_KINDS | NEGATIVE_ADJUSTMENT_KINDS


def revalidate(model, value):
    """Reconstruct mutable typed inputs, including every nested model."""
    if isinstance(value, model):
        value = value.model_dump(mode="python")
    return model.model_validate(value)


def _validate_identifier(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_IDENTIFIER_LENGTH
        or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    ):
        raise ValueError("invalid identifier")
    return value.strip()


def _validate_currency(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("currency must be a three-letter code")
    normalized = value.strip().upper()
    if len(normalized) != 3 or not normalized.isascii() or not normalized.isalpha():
        raise ValueError("currency must be a three-letter code")
    return normalized


def _validate_nonnegative_decimal(value: Any, *, field_label: str = "amount") -> Decimal:
    if isinstance(value, (bool, float)):
        raise ValueError(f"{field_label} must be a Decimal, integer, or decimal string, never float or bool")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, (int, str)):
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"{field_label} must not be blank")
        dec = Decimal(str(value).strip())
    else:
        raise ValueError(f"{field_label} must be a Decimal, integer, or decimal string")
    if not dec.is_finite() or dec < 0:
        raise ValueError(f"{field_label} must be finite and non-negative")
    return dec


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AssessmentStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class ScenarioType(StrEnum):
    BASELINE = "baseline"
    SETTLEMENT = "settlement"
    IDR = "idr"
    CORRECT_REPROCESS = "correct_reprocess"
    WITHDRAW_CLOSE = "withdraw_close"
    OTHER = "other"


class MoneyEntry(StrictModel):
    entry_id: str = Field(min_length=1)
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    date: Date | None = None
    source_reference: str | None = None
    provenance: str | None = None
    kind: Literal["payment", "increase", "decrease", "credit", "add"] = "payment"

    @field_validator("amount")
    @classmethod
    def finite_nonnegative(cls, value: Decimal) -> Decimal:
        if not value.is_finite() or value < 0:
            raise ValueError("amount must be a finite nonnegative Decimal")
        return value

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value


class ClaimFinancials(StrictModel):
    currency: str = Field(min_length=3, max_length=3)
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    disputed_amount: Decimal | None = None
    remaining_disputed_amount: Decimal | None = None
    initial_payment: MoneyEntry | None = None
    additional_payments: list[MoneyEntry] = Field(default_factory=list)
    adjustments: list[MoneyEntry] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value: str) -> str:
        value = value.upper()
        if not value.isalpha(): raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("billed_amount", "allowed_amount", "disputed_amount", "remaining_disputed_amount")
    @classmethod
    def monetary_value(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and (not value.is_finite() or value < 0):
            raise ValueError("monetary values must be finite and nonnegative")
        return value

    @model_validator(mode="after")
    def validate_entries(self):
        entries = ([self.initial_payment] if self.initial_payment else []) + self.additional_payments + self.adjustments
        ids = [e.entry_id for e in entries]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate financial entry IDs are not allowed")
        if any(e.currency != self.currency for e in entries):
            raise ValueError("financial entry currency must match claim currency")
        return self


class ExplicitCost(StrictModel):
    name: str = Field(min_length=1)
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    source_reference: str | None = None
    provenance: str | None = None

    @field_validator("amount")
    @classmethod
    def valid_amount(cls, value):
        if not value.is_finite() or value < 0: raise ValueError("cost must be finite and nonnegative")
        return value


class RateAssumption(StrictModel):
    annual_rate: Decimal
    days: int = Field(ge=0)
    principal: Decimal
    rule_id: str
    rule_version: str
    source_reference: str
    approved: bool = False
    enabled: bool = False
    currency: str

    @field_validator("annual_rate", "principal")
    @classmethod
    def valid_rate_amount(cls, value):
        if not value.is_finite() or value < 0:
            raise ValueError("rate and principal must be finite and nonnegative")
        return value


class ScenarioAssumption(StrictModel):
    scenario_id: str = Field(min_length=1)
    scenario_type: ScenarioType
    proposed_settlement_amount: Decimal | None = None
    potential_award_amount: Decimal | None = None
    corrected_payment_amount: Decimal | None = None
    administrative_fee: Decimal | None = None
    idre_fee: Decimal | None = None
    operating_cost: Decimal | None = None
    legal_cost: Decimal | None = None
    other_costs: list[ExplicitCost] = Field(default_factory=list)
    timing_cost: Decimal | None = None
    timing_days: int | None = Field(default=None, ge=0)
    interest_or_penalty: RateAssumption | None = None
    currency: str
    source_references: list[str] = Field(default_factory=list)

    @field_validator("proposed_settlement_amount", "potential_award_amount", "corrected_payment_amount",
                     "administrative_fee", "idre_fee", "operating_cost", "legal_cost", "timing_cost")
    @classmethod
    def valid_money(cls, value):
        if value is not None and (not value.is_finite() or value < 0): raise ValueError("amount must be finite and nonnegative")
        return value


class PredictionInput(StrictModel):
    provenance: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    approved: bool = False
    eligible: bool = False
    win_probability: Decimal | None = None
    award_low: Decimal | None = None
    award_high: Decimal | None = None
    confidence_interval: dict[str, Any] | None = None
    top_factors: list[str] = Field(default_factory=list)
    similar_cases: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)

    @field_validator("win_probability")
    @classmethod
    def probability_range(cls, value):
        if value is not None and (not value.is_finite() or value < 0 or value > 1):
            raise ValueError("win_probability must be between 0 and 1")
        return value

    @model_validator(mode="after")
    def award_range_consistency(self):
        if self.award_low is not None and (not self.award_low.is_finite() or self.award_low < 0):
            raise ValueError("award_low must be finite and nonnegative")
        if self.award_high is not None and (not self.award_high.is_finite() or self.award_high < 0):
            raise ValueError("award_high must be finite and nonnegative")
        if self.award_low is not None and self.award_high is not None and self.award_low > self.award_high:
            raise ValueError("award_low cannot exceed award_high")
        return self


class FinancialAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID = Field(default_factory=uuid4)
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_reference: str | None = None
    payer_entity_reference: str | None = None
    financials: ClaimFinancials
    scenarios: list[ScenarioAssumption] = Field(default_factory=list)
    py05_qpa_validation: dict[str, Any] | None = None
    py07_eligibility: dict[str, Any] | None = None
    py08_deadline: dict[str, Any] | None = None
    py11_batching: dict[str, Any] | None = None
    prediction: PredictionInput | None = None

    @model_validator(mode="after")
    def scenario_consistency(self):
        ids = [s.scenario_id for s in self.scenarios]
        if len(ids) != len(set(ids)): raise ValueError("scenario_id values must be unique")
        for scenario in self.scenarios:
            if scenario.currency.upper() != self.financials.currency:
                raise ValueError("scenario currency must match claim currency")
            if any(cost.currency.upper() != self.financials.currency for cost in scenario.other_costs):
                raise ValueError("scenario cost currency must match claim currency")
        return self


class CalculationTrace(StrictModel):
    calculation_name: str
    input_references: list[str]
    formula: str
    result: Decimal | None
    currency: str
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ScenarioResult(StrictModel):
    scenario_id: str
    scenario_type: ScenarioType
    status: AssessmentStatus
    gross_payment: Decimal | None
    costs: Decimal | None
    total_exposure: Decimal | None
    delta_vs_baseline: Decimal | None
    currency: str
    missing_information: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FinancialAssessmentResponse(StrictModel):
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    assessment_timestamp: datetime
    status: AssessmentStatus
    currency: str
    current_payment_total: Decimal | None
    baseline_exposure: Decimal | None
    remaining_disputed_amount: Decimal | None
    scenarios: list[ScenarioResult]
    calculations: list[CalculationTrace]
    missing_information: list[str]
    warnings: list[str]
    conflict_codes: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    human_review_required: bool
    human_review_reasons: list[str]
    prediction_status: str
    prediction: PredictionInput | None = None
    limitations: list[str]
    authorization_statement: str = "No settlement, denial, submission, attestation or payment is authorized by this assessment."
    is_authorization: bool = False
    validation_errors: list[str] = Field(default_factory=list)
    configuration_governance: dict[str, Any] | None = None


class FinancialRule(StrictModel):
    rule_id: str
    rule_version: str
    name: str
    amount: Decimal | None = None
    annual_rate: Decimal | None = None
    currency: str
    effective_from: Date | None = None
    effective_to: Date | None = None
    applicability_conditions: dict[str, Any] = Field(default_factory=dict)
    approval_status: str = "draft"
    enabled: bool = False
    source_reference: str
    fixture_only: bool = False


class PY12Config(StrictModel):
    ruleset_version: str = "py12-empty-production-v1"
    rules: list[FinancialRule] = Field(default_factory=list)
    allow_test_fixtures: bool = False
    decimal_places: int = Field(default=2, ge=0, le=8)
    configuration_name: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None
