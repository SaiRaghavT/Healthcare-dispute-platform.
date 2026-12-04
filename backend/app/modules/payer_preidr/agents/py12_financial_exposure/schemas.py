"""Strict, Decimal-based PY-12 contracts."""
from __future__ import annotations

from datetime import date as Date, datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Computational bounds; never regulatory limits or fee caps.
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

CostCategory = Literal["administrative_fee", "idre_fee", "operating_cost", "legal_cost", "timing_cost"]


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
        try:
            dec = Decimal(value.strip() if isinstance(value, str) else value)
        except InvalidOperation as exc:
            raise ValueError(f"{field_label} must be a valid finite Decimal") from exc
    else:
        raise ValueError(f"{field_label} must be a finite nonnegative Decimal")
    if not dec.is_finite() or dec < 0:
        raise ValueError(f"{field_label} must be a finite nonnegative Decimal")
    if len(dec.as_tuple().digits) > MAX_DECIMAL_DIGITS:
        raise ValueError(f"{field_label} exceeds maximum supported decimal precision")
    return dec


def _validate_aware_datetime(value: datetime | None, *, field_label: str = "timestamp") -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise ValueError(f"{field_label} must include a timezone offset")
    return value


def _clean_references(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))


def bounded_request(data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    pending: list[Any] = [data]
    nodes, size = 0, 0
    while pending:
        value = pending.pop()
        nodes += 1
        if nodes > MAX_REQUEST_NODES:
            raise ValueError("request_structure_limit_exceeded")
        if isinstance(value, BaseModel):
            pending.append(dict(value))
        elif isinstance(value, dict):
            if len(value) * 2 + len(pending) > MAX_REQUEST_NODES:
                raise ValueError("request_structure_limit_exceeded")
            if any(not isinstance(key, str) for key in value):
                raise ValueError("request_keys_must_be_strings")
            pending.extend(value.keys())
            pending.extend(value.values())
            size += len(value) * 4
        elif isinstance(value, (list, tuple)):
            if len(value) + len(pending) > MAX_REQUEST_NODES:
                raise ValueError("request_structure_limit_exceeded")
            pending.extend(value)
            size += len(value) * 2
        elif isinstance(value, str):
            if len(value) > MAX_REQUEST_BYTES:
                raise ValueError("request_size_limit_exceeded")
            size += len(value.encode("utf-8")) + 2
        elif value is None or isinstance(value, (bool, int, float, Decimal, Date, UUID)):
            size += len(str(value)) + 2
        else:
            raise ValueError("unsupported_request_value_type")
        if size > MAX_REQUEST_BYTES:
            raise ValueError("request_size_limit_exceeded")
    return data


def revalidate(model: type[BaseModel], value: Any):
    """Revalidate typed inputs recursively so post-construction mutations cannot bypass checks."""
    if isinstance(value, model):
        dumped = value.model_dump(mode="python")
        bounded_request(dumped)
        return model.model_validate(dumped)
    return model.model_validate(value)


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
    entry_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    date: Date | None = None
    source_reference: str | None = None
    provenance: str | None = None
    kind: Literal["payment", "increase", "decrease", "credit", "add", "debit", "reversal"] = "payment"

    @field_validator("entry_id")
    @classmethod
    def valid_entry_id(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("amount", mode="before")
    @classmethod
    def finite_nonnegative(cls, value: Any) -> Decimal:
        return _validate_nonnegative_decimal(value, field_label="amount")

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return _validate_currency(value)


class ClaimFinancials(StrictModel):
    currency: str = Field(min_length=3, max_length=3)
    billed_amount: Decimal | None = None
    allowed_amount: Decimal | None = None
    disputed_amount: Decimal | None = None
    remaining_disputed_amount: Decimal | None = None
    initial_payment: MoneyEntry | None = None
    additional_payments: list[MoneyEntry] = Field(default_factory=list, max_length=MAX_PAYMENT_ENTRIES)
    adjustments: list[MoneyEntry] = Field(default_factory=list, max_length=MAX_ADJUSTMENTS)
    source_references: list[str] = Field(default_factory=list)

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value: str) -> str:
        return _validate_currency(value)

    @field_validator("billed_amount", "allowed_amount", "disputed_amount", "remaining_disputed_amount", mode="before")
    @classmethod
    def monetary_value(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return _validate_nonnegative_decimal(value, field_label="monetary value")

    @field_validator("source_references")
    @classmethod
    def clean_sources(cls, values: list[str]) -> list[str]:
        return _clean_references(values)

    @model_validator(mode="after")
    def validate_entries(self):
        if self.initial_payment is not None and self.initial_payment.kind != "payment":
            raise ValueError("initial_payment entry kind must be 'payment'")
        if any(e.kind != "payment" for e in self.additional_payments):
            raise ValueError("additional_payments entries must use kind 'payment'")
        if any(e.kind not in ADJUSTMENT_KINDS for e in self.adjustments):
            raise ValueError(
                "adjustment entries must specify an explicit adjustment kind "
                "(increase, credit, add, decrease, debit, or reversal)"
            )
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

    @field_validator("amount", mode="before")
    @classmethod
    def valid_amount(cls, value: Any) -> Decimal:
        return _validate_nonnegative_decimal(value, field_label="cost")

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return _validate_currency(value)


class RateAssumption(StrictModel):
    annual_rate: Decimal
    days: int = Field(ge=0)
    principal: Decimal
    rule_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    rule_version: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    source_reference: str = Field(min_length=1)
    approved: bool = False
    enabled: bool = False
    currency: str = Field(min_length=3, max_length=3)

    @field_validator("rule_id", "rule_version")
    @classmethod
    def valid_ids(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("annual_rate", "principal", mode="before")
    @classmethod
    def valid_rate_amount(cls, value: Any) -> Decimal:
        return _validate_nonnegative_decimal(value, field_label="rate or principal")

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return _validate_currency(value)


class ScenarioAssumption(StrictModel):
    scenario_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    scenario_type: ScenarioType
    amount_basis: Literal["incremental", "total"] | None = None
    proposed_settlement_amount: Decimal | None = None
    potential_award_amount: Decimal | None = None
    corrected_payment_amount: Decimal | None = None
    administrative_fee: Decimal | None = None
    idre_fee: Decimal | None = None
    operating_cost: Decimal | None = None
    legal_cost: Decimal | None = None
    other_costs: list[ExplicitCost] = Field(default_factory=list, max_length=MAX_OTHER_COSTS)
    timing_cost: Decimal | None = None
    not_applicable_costs: list[CostCategory] = Field(default_factory=list)
    timing_days: int | None = Field(default=None, ge=0)
    interest_or_penalty: RateAssumption | None = None
    currency: str = Field(min_length=3, max_length=3)
    source_references: list[str] = Field(default_factory=list)

    @field_validator("scenario_id")
    @classmethod
    def valid_scenario_id(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator(
        "proposed_settlement_amount",
        "potential_award_amount",
        "corrected_payment_amount",
        "administrative_fee",
        "idre_fee",
        "operating_cost",
        "legal_cost",
        "timing_cost",
        mode="before",
    )
    @classmethod
    def valid_money(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return _validate_nonnegative_decimal(value, field_label="scenario amount")

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return _validate_currency(value)

    @field_validator("source_references")
    @classmethod
    def clean_sources(cls, values: list[str]) -> list[str]:
        return _clean_references(values)

    @model_validator(mode="after")
    def validate_scenario_consistency(self):
        self.not_applicable_costs = list(dict.fromkeys(self.not_applicable_costs))
        for cost_name in self.not_applicable_costs:
            if getattr(self, cost_name) is not None:
                raise ValueError(f"{cost_name} cannot be both supplied and marked not applicable")
        if self.scenario_type == ScenarioType.BASELINE and self.amount_basis == "incremental":
            raise ValueError("baseline scenario cannot use incremental amount_basis")
        if self.interest_or_penalty is not None and self.interest_or_penalty.currency != self.currency:
            raise ValueError("interest_or_penalty currency must match scenario currency")
        return self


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

    @field_validator("win_probability", mode="before")
    @classmethod
    def probability_range(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        dec = _validate_nonnegative_decimal(value, field_label="win_probability")
        if dec > 1:
            raise ValueError("win_probability must be between 0 and 1")
        return dec

    @field_validator("award_low", "award_high", mode="before")
    @classmethod
    def award_valid(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return _validate_nonnegative_decimal(value, field_label="award bound")

    @model_validator(mode="after")
    def award_range_consistency(self):
        if self.award_low is not None and self.award_high is not None and self.award_low > self.award_high:
            raise ValueError("award_low cannot exceed award_high")
        return self


class FinancialAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment_id: UUID = Field(default_factory=uuid4)
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_reference: str | None = None
    payer_entity_reference: str | None = None
    financials: ClaimFinancials
    scenarios: list[ScenarioAssumption] = Field(default_factory=list, max_length=MAX_SCENARIOS)
    py05_qpa_validation: dict[str, Any] | None = None
    py07_eligibility: dict[str, Any] | None = None
    py08_deadline: dict[str, Any] | None = None
    py11_batching: dict[str, Any] | None = None
    prediction: PredictionInput | None = None

    @model_validator(mode="before")
    @classmethod
    def enforce_request_bounds(cls, data: Any) -> Any:
        return bounded_request(data)

    @field_validator("dispute_id", "correlation_id")
    @classmethod
    def valid_identifiers(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("assessment_timestamp")
    @classmethod
    def aware_assessment_timestamp(cls, value: datetime) -> datetime:
        return _validate_aware_datetime(value, field_label="assessment_timestamp")

    @model_validator(mode="after")
    def scenario_consistency(self):
        ids = [s.scenario_id for s in self.scenarios]
        if len(ids) != len(set(ids)):
            raise ValueError("scenario_id values must be unique")
        for scenario in self.scenarios:
            if scenario.currency != self.financials.currency:
                raise ValueError("scenario currency must match claim currency")
            if any(cost.currency != self.financials.currency for cost in scenario.other_costs):
                raise ValueError("scenario cost currency must match claim currency")
            if scenario.interest_or_penalty is not None and scenario.interest_or_penalty.currency != self.financials.currency:
                raise ValueError("scenario interest currency must match claim currency")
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
    amount_basis: Literal["incremental", "total"] | None = None
    gross_payment: Decimal | None
    historical_payments: Decimal | None = None
    incremental_payment: Decimal | None = None
    costs: Decimal | None
    incremental_exposure: Decimal | None = None
    lifetime_exposure: Decimal | None = None
    total_exposure: Decimal | None
    delta_vs_baseline: Decimal | None
    currency: str
    missing_information: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FinancialAssessmentResponse(StrictModel):
    configuration_governance: dict[str, Any] | None = None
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
    conflict_codes: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    applied_rule_references: list[str] = Field(default_factory=list)
    warnings: list[str]
    human_review_required: bool
    human_review_reasons: list[str]
    prediction_status: str
    prediction: PredictionInput | None = None
    limitations: list[str]
    authorization_statement: str = "No settlement, denial, submission, attestation or payment is authorized by this assessment."
    is_authorization: bool = False
    validation_errors: list[str] = Field(default_factory=list)


class FinancialRule(StrictModel):
    rule_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    rule_version: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    name: str = Field(min_length=1)
    rule_kind: Literal["interest_penalty", "fee_schedule", "other"] = "other"
    amount: Decimal | None = None
    annual_rate: Decimal | None = None
    currency: str = Field(min_length=3, max_length=3)
    effective_from: Date | None = None
    effective_to: Date | None = None
    applicability_conditions: dict[str, Any] = Field(default_factory=dict)
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    enabled: bool = False
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    owner: str | None = None
    approver: str | None = None
    approval_reference: str | None = None
    approved_at: datetime | None = None
    fixture_only: bool = False

    @field_validator("rule_id", "rule_version")
    @classmethod
    def valid_rule_ids(cls, value: str) -> str:
        return _validate_identifier(value)

    @field_validator("amount", "annual_rate", mode="before")
    @classmethod
    def valid_rule_money(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return _validate_nonnegative_decimal(value, field_label="rule amount or rate")

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return _validate_currency(value)

    @field_validator("approved_at")
    @classmethod
    def aware_approved_at(cls, value: datetime | None) -> datetime | None:
        return _validate_aware_datetime(value, field_label="approved_at")

    @model_validator(mode="after")
    def validate_rule_governance(self):
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if self.approval_status == "approved" and not self.fixture_only:
            missing_meta = []
            if not self.owner or not self.approver:
                missing_meta.append("owner and approver")
            if not self.approval_reference or self.approved_at is None:
                missing_meta.append("approval_reference and approved_at")
            if not self.source_pinpoint:
                missing_meta.append("source_pinpoint")
            if self.effective_from is None:
                missing_meta.append("effective_from")
            if missing_meta:
                raise ValueError("approved production financial rules require " + ", ".join(missing_meta))
        if self.enabled and self.approval_status != "approved":
            self.enabled = False
        return self


class PY12Config(StrictModel):
    configuration_name: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None
    ruleset_version: str = "py12-empty-production-v1"
    rules: list[FinancialRule] = Field(default_factory=list, max_length=MAX_RULES)
    allow_test_fixtures: bool = False
    decimal_places: int = Field(default=2, ge=0, le=8)

    @model_validator(mode="before")
    @classmethod
    def enforce_config_bounds(cls, data: Any) -> Any:
        return bounded_request(data)

    @model_validator(mode="after")
    def unique_rule_ids(self):
        ids = [rule.rule_id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("financial rule_id values must be unique")
        return self
