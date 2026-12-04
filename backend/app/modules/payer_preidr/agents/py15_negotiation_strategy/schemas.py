"""Strict negotiation schemas and exact adapters to existing payer-agent outputs."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
import math
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...qpa_schemas import QPAValidationOutput
from ..py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from ..py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from ..py11_batching.schemas import BatchAssessmentResponse
from ..py12_financial_exposure.schemas import FinancialAssessmentResponse, PredictionInput, ScenarioResult, ScenarioType
from ..py13_dispute_triage.schemas import TriageAssessmentResponse


# Computational processing safeguards only; never regulatory or settlement thresholds.
MAX_REQUEST_BYTES = 1_000_000
MAX_REQUEST_NODES = 100_000
MAX_REQUEST_DEPTH = 50
MAX_RULES = 100
MAX_IDENTIFIER_LENGTH = 256
MAX_DECIMAL_DIGITS = 40


def bounded_request(data: Any) -> Any:
    """Enforce bounded traversal depth, node count, byte size, and finite leaf types."""
    pending: list[tuple[Any, int]] = [(data, 0)]
    nodes, size = 0, 0
    while pending:
        value, depth = pending.pop()
        nodes += 1
        if nodes > MAX_REQUEST_NODES or depth > MAX_REQUEST_DEPTH:
            raise ValueError("request_structure_limit_exceeded")
        if isinstance(value, BaseModel):
            pending.append((dict(value), depth + 1))
        elif isinstance(value, dict):
            if len(value) * 2 + len(pending) > MAX_REQUEST_NODES:
                raise ValueError("request_structure_limit_exceeded")
            if any(not isinstance(key, str) for key in value):
                raise ValueError("request_keys_must_be_strings")
            pending.extend((item, depth + 1) for pair in value.items() for item in pair)
            size += len(value) * 4
        elif isinstance(value, (list, tuple)):
            if len(value) + len(pending) > MAX_REQUEST_NODES:
                raise ValueError("request_structure_limit_exceeded")
            pending.extend((item, depth + 1) for item in value)
            size += len(value) * 2
        elif isinstance(value, str):
            if len(value) > MAX_REQUEST_BYTES:
                raise ValueError("request_size_limit_exceeded")
            size += len(value.encode("utf-8")) + 2
        elif value is None or isinstance(value, (bool, int, float, Decimal, date, datetime, UUID)):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("request_value_must_be_finite")
            size += len(str(value)) + 2
        else:
            raise ValueError("unsupported_request_value_type")
        if size > MAX_REQUEST_BYTES:
            raise ValueError("request_size_limit_exceeded")
    return data


def revalidate(model: type[BaseModel], value: Any):
    """Reconstruct every nested model, including mutated models embedded in containers."""
    bounded_request(value)

    def _plain(item: Any) -> Any:
        if isinstance(item, BaseModel):
            item = dict(item)
        if isinstance(item, dict):
            return {key: _plain(val) for key, val in item.items()}
        if isinstance(item, (list, tuple)):
            return [_plain(val) for val in item]
        return item

    return model.model_validate(_plain(value))


def _validate_nonnegative_decimal(value: Any, *, field_label: str = "amount", allow_none: bool = False) -> Decimal | None:
    if value is None and allow_none:
        return None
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
        raise ValueError(f"{field_label} must be finite and nonnegative")
    if len(dec.as_tuple().digits) > MAX_DECIMAL_DIGITS or abs(dec.adjusted()) > MAX_DECIMAL_DIGITS:
        raise ValueError(f"{field_label} exceeds maximum supported decimal precision")
    return dec


def _validate_aware_datetime(value: datetime | None, *, field_label: str = "timestamp") -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise ValueError(f"{field_label} must include a timezone offset")
    return value


def _validate_nonblank_optional(value: str | None, *, label: str) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} must not be blank")
    return stripped


def _validate_distinct_approver(owner: str | None, approver: str | None, *, approver_label: str = "approver") -> None:
    if owner and approver and owner.strip().casefold() == approver.strip().casefold():
        raise ValueError(f"owner and {approver_label} must be distinct for independent approval")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class StrategyClass(StrEnum):
    NEGOTIATE = "NEGOTIATE"
    EARLY_SETTLEMENT = "EARLY_SETTLEMENT"
    HOLD_FOR_REVIEW = "HOLD_FOR_REVIEW"
    GATHER_EVIDENCE = "GATHER_EVIDENCE"
    CORRECT_AND_REASSESS = "CORRECT_AND_REASSESS"
    PROCEED_TO_NEXT_STAGE = "PROCEED_TO_NEXT_STAGE"
    NO_RECOMMENDATION = "NO_RECOMMENDATION"


class NegotiationEventType(StrEnum):
    PAYER_OFFER = "PAYER_OFFER"
    PROVIDER_COUNTEROFFER = "PROVIDER_COUNTEROFFER"
    CONCESSION = "CONCESSION"
    OTHER = "OTHER"


class NegotiationDecisionStatus(StrEnum):
    PROPOSED = "PROPOSED"
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    COUNTERED = "COUNTERED"
    WITHDRAWN = "WITHDRAWN"
    EXPIRED = "EXPIRED"


class ApprovalStatus(StrEnum):
    NOT_REQUESTED = "NOT_REQUESTED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class AgentName(StrEnum):
    PY05 = "PY-05"
    PY07 = "PY-07"
    PY08 = "PY-08"
    PY11 = "PY-11"
    PY12 = "PY-12"
    PY13 = "PY-13"
    PY14 = "PY-14"


class SimilarDisputeContext(StrictModel):
    status: Literal["MATCHES_FOUND", "INSUFFICIENT_DATA"] = "INSUFFICIENT_DATA"
    match_count: int = Field(default=0, ge=0)
    top_similarity_score: Decimal | None = None
    historical_outcomes: list[str] = Field(default_factory=list)
    settlement_amounts: list[Decimal] = Field(default_factory=list)
    pattern_categories: list[str] = Field(default_factory=list)
    recurring_issues: list[str] = Field(default_factory=list)
    matching_attributes: list[str] = Field(default_factory=list)
    historical_resolution_summary: str | None = None
    similarity_rationale: str | None = None
    review_required: bool = False
    tenant_reference: str | None = None


class ConditionField(StrEnum):
    PY05_STATUS = "py05_status"
    PY07_STATUS = "py07_status"
    PY08_OVERALL_STATUS = "py08_overall_status"
    PY08_DEADLINE_STATUS = "py08_deadline_status"
    PY11_STATUS = "py11_status"
    PY12_STATUS = "py12_status"
    PY12_SCENARIO_STATUS = "py12_scenario_status"
    PY12_SCENARIO_TYPE = "py12_scenario_type"
    PY07_POTENTIAL_ELIGIBILITY = "py07_potential_federal_idr_eligibility"
    PY13_PRIORITY = "py13_priority"
    PY13_PRIORITY_STATUS = "py13_priority_status"
    PY13_ESCALATION = "py13_escalation_required"


class FinancialAuthority(StrictModel):
    authority_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    authority_reference: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    owner: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    source_reference: str | None = None
    fixture_only: bool = False
    maximum_offer_amount: Decimal
    maximum_concession_amount: Decimal | None = None
    currency: str = Field(min_length=3, max_length=3)

    @field_validator("maximum_offer_amount", mode="before")
    @classmethod
    def authority_offer_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="authority maximum offer")

    @field_validator("maximum_concession_amount", mode="before")
    @classmethod
    def authority_concession_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="authority maximum concession", allow_none=True)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("owner", "approved_by", "source_reference")
    @classmethod
    def authority_metadata_nonblank(cls, value, info):
        return _validate_nonblank_optional(value, label=info.field_name)

    @field_validator("approved_at")
    @classmethod
    def approved_at_aware(cls, value):
        return _validate_aware_datetime(value, field_label="approved_at")

    @model_validator(mode="after")
    def authority_governance(self):
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("authority effective_to must be on or after effective_from")
        _validate_distinct_approver(self.owner, self.approved_by, approver_label="approved_by")
        if self.approval_status == "approved" and (not self.approved_by or not self.approved_at or not self.effective_from):
            raise ValueError("approved financial authority requires approver, approved_at and effective_from")
        return self


class CounterofferPolicy(StrictModel):
    allow_another_counteroffer_when_within_limits: bool | None = None
    escalate_when_outside_limits: bool | None = None


class ConcessionRule(StrictModel):
    rule_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    name: str = Field(min_length=1)
    rule_version: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    enabled: bool = False
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    fixture_only: bool = False
    effective_from: date | None = None
    effective_to: date | None = None
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    owner: str | None = None
    approver: str | None = None
    approval_reference: str | None = None
    approved_at: datetime | None = None
    maximum_concession_amount: Decimal
    recommended_concession_amount: Decimal | None = None
    currency: str = Field(min_length=3, max_length=3)
    exposure_basis: Literal["remaining_disputed_amount", "baseline_exposure"]
    financial_authority: FinancialAuthority | None = None

    @field_validator("maximum_concession_amount", mode="before")
    @classmethod
    def concession_max_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="concession maximum")

    @field_validator("recommended_concession_amount", mode="before")
    @classmethod
    def concession_rec_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="recommended concession", allow_none=True)

    @field_validator("currency")
    @classmethod
    def concession_currency(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("owner", "approver", "approval_reference", "source_pinpoint")
    @classmethod
    def concession_metadata_nonblank(cls, value, info):
        return _validate_nonblank_optional(value, label=info.field_name)

    @field_validator("approved_at")
    @classmethod
    def concession_approved_at_aware(cls, value):
        return _validate_aware_datetime(value, field_label="approved_at")

    @model_validator(mode="after")
    def concession_governance(self):
        if self.recommended_concession_amount is not None and self.recommended_concession_amount > self.maximum_concession_amount:
            raise ValueError("recommended concession cannot exceed configured maximum")
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("concession rule effective_to must be on or after effective_from")
        _validate_distinct_approver(self.owner, self.approver)
        if self.approval_status == "approved" and not self.fixture_only:
            missing = []
            if not self.owner or not self.approver:
                missing.append("owner and approver")
            if self.effective_from is None:
                missing.append("effective_from")
            if self.approved_at is None or not self.approval_reference:
                missing.append("approval_reference and approved_at")
            if not self.source_pinpoint:
                missing.append("source_pinpoint")
            if missing:
                raise ValueError("approved production concession rules require " + ", ".join(missing))
        if self.enabled and self.approval_status != "approved":
            self.enabled = False
        return self


class NegotiationEvent(StrictModel):
    event_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    round_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    round_number: int = Field(ge=1)
    event_type: NegotiationEventType
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    timestamp: datetime
    source_actor: str | None = None
    decision_status: NegotiationDecisionStatus
    human_approval_status: ApprovalStatus = ApprovalStatus.NOT_REQUESTED
    approved_by: str | None = None
    approved_at: datetime | None = None
    rationale: str = ""
    supporting_references: list[str] = Field(default_factory=list)

    @field_validator("amount", mode="before")
    @classmethod
    def event_amount_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="event amount")

    @field_validator("currency")
    @classmethod
    def event_currency(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("timestamp", "approved_at")
    @classmethod
    def event_times_aware(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("event timestamps must include a timezone offset")
        return value

    @model_validator(mode="after")
    def approval_consistency(self):
        if self.human_approval_status == ApprovalStatus.APPROVED and (not self.approved_by or not self.approved_at):
            raise ValueError("approved event requires approved_by and approved_at")
        if self.decision_status == NegotiationDecisionStatus.ACCEPTED and self.human_approval_status != ApprovalStatus.APPROVED:
            raise ValueError("accepted negotiation event requires explicit human approval metadata")
        return self


class CounterofferRequest(StrictModel):
    provider_counteroffer: Decimal
    previous_payer_offer: Decimal | None = None
    currency: str = Field(min_length=3, max_length=3)
    round_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    round_number: int = Field(ge=1)
    timestamp: datetime
    source_actor: str | None = None
    supporting_references: list[str] = Field(default_factory=list)
    financial_authority_reference: str | None = None

    @field_validator("provider_counteroffer", mode="before")
    @classmethod
    def counteroffer_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="provider counteroffer")

    @field_validator("previous_payer_offer", mode="before")
    @classmethod
    def previous_offer_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="previous payer offer", allow_none=True)

    @field_validator("currency")
    @classmethod
    def counter_currency(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("timestamp")
    @classmethod
    def counter_time_aware(cls, value):
        return _validate_aware_datetime(value, field_label="counteroffer timestamp")


class ConcessionRequest(StrictModel):
    proposed_amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    source_reference: str | None = None

    @field_validator("proposed_amount", mode="before")
    @classmethod
    def proposed_concession_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="proposed concession")

    @field_validator("currency")
    @classmethod
    def proposed_concession_currency(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value


class NegotiationCondition(StrictModel):
    field: ConditionField
    any_of: list[str] = Field(min_length=1)


class FinancialCondition(StrictModel):
    exposure_basis: Literal["remaining_disputed_amount", "baseline_exposure"]
    currency: str = Field(min_length=3, max_length=3)
    minimum_amount: Decimal | None = None
    maximum_amount: Decimal | None = None

    @field_validator("minimum_amount", "maximum_amount", mode="before")
    @classmethod
    def valid_bound(cls, value):
        return _validate_nonnegative_decimal(value, field_label="financial condition bound", allow_none=True)

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @model_validator(mode="after")
    def bound_order(self):
        if self.minimum_amount is None and self.maximum_amount is None:
            raise ValueError("at least one financial condition bound is required")
        if self.minimum_amount is not None and self.maximum_amount is not None and self.minimum_amount > self.maximum_amount:
            raise ValueError("minimum_amount must not exceed maximum_amount")
        return self


class NegotiationRule(StrictModel):
    rule_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    name: str = Field(min_length=1)
    rule_version: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    strategy: StrategyClass
    conditions: list[NegotiationCondition] = Field(default_factory=list)
    financial_conditions: list[FinancialCondition] = Field(default_factory=list)
    required_contexts: list[AgentName] = Field(default_factory=list)
    precedence: int = 0
    enabled: bool = False
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    fixture_only: bool = False
    effective_from: date | None = None
    effective_to: date | None = None
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    financial_authority_reference: str | None = None
    rationale: str = Field(min_length=1)
    next_action: str = Field(min_length=1)
    human_review_required: bool = True
    owner: str | None = None
    approver: str | None = None
    approval_reference: str | None = None
    approved_at: datetime | None = None

    @field_validator("owner", "approver", "approval_reference", "source_pinpoint")
    @classmethod
    def rule_metadata_nonblank(cls, value, info):
        return _validate_nonblank_optional(value, label=info.field_name)

    @field_validator("approved_at")
    @classmethod
    def rule_approved_at_aware(cls, value):
        return _validate_aware_datetime(value, field_label="approved_at")

    @model_validator(mode="after")
    def validate_rule(self):
        if self.strategy == StrategyClass.NO_RECOMMENDATION:
            raise ValueError("NO_RECOMMENDATION is reserved for the no-match result")
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("rule effective_to must be on or after effective_from")
        _validate_distinct_approver(self.owner, self.approver)
        if self.approval_status == "approved" and not self.fixture_only:
            missing = []
            if not self.owner or not self.approver:
                missing.append("owner and approver")
            if self.effective_from is None:
                missing.append("effective_from")
            if self.approved_at is None or not self.approval_reference:
                missing.append("approval_reference and approved_at")
            if not self.source_pinpoint:
                missing.append("source_pinpoint")
            if missing:
                raise ValueError("approved production rules require " + ", ".join(missing))
        if len({(condition.field, tuple(condition.any_of)) for condition in self.conditions}) != len(self.conditions):
            raise ValueError("duplicate conditions are not allowed")
        if self.enabled and self.approval_status != "approved":
            self.enabled = False
        return self


class OfferRangeRule(StrictModel):
    rule_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    name: str = Field(min_length=1)
    rule_version: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    enabled: bool = False
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    fixture_only: bool = False
    effective_from: date | None = None
    effective_to: date | None = None
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    owner: str | None = None
    approver: str | None = None
    approval_reference: str | None = None
    approved_at: datetime | None = None
    minimum_offer: Decimal
    maximum_offer: Decimal
    recommended_initial_offer: Decimal | None = None
    currency: str = Field(min_length=3, max_length=3)
    exposure_basis: Literal["remaining_disputed_amount", "baseline_exposure"]
    required_eligibility_statuses: list[str] = Field(min_length=1)
    required_deadline_statuses: list[str] = Field(min_length=1)
    counteroffer_policy: "CounterofferPolicy | None" = None
    rounding_places: int = Field(default=2, ge=0, le=8)
    financial_authority: FinancialAuthority | None = None

    @field_validator("minimum_offer", "maximum_offer", mode="before")
    @classmethod
    def offer_bound_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="offer range bound")

    @field_validator("recommended_initial_offer", mode="before")
    @classmethod
    def offer_amount_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="recommended initial offer", allow_none=True)

    @field_validator("currency")
    @classmethod
    def offer_currency_upper(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("owner", "approver", "approval_reference", "source_pinpoint")
    @classmethod
    def offer_metadata_nonblank(cls, value, info):
        return _validate_nonblank_optional(value, label=info.field_name)

    @field_validator("approved_at")
    @classmethod
    def offer_approved_at_aware(cls, value):
        return _validate_aware_datetime(value, field_label="approved_at")

    @model_validator(mode="after")
    def validate_range_governance(self):
        if self.minimum_offer > self.maximum_offer:
            raise ValueError("minimum_offer must be <= maximum_offer")
        if self.recommended_initial_offer is not None and not self.minimum_offer <= self.recommended_initial_offer <= self.maximum_offer:
            raise ValueError("recommended_initial_offer must be within the configured permitted range")
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("offer rule effective_to must be on or after effective_from")
        _validate_distinct_approver(self.owner, self.approver)
        if self.approval_status == "approved" and not self.fixture_only:
            missing = []
            if not self.owner or not self.approver:
                missing.append("owner and approver")
            if self.effective_from is None:
                missing.append("effective_from")
            if self.approved_at is None or not self.approval_reference:
                missing.append("approval_reference and approved_at")
            if not self.source_pinpoint:
                missing.append("source_pinpoint")
            if missing:
                raise ValueError("approved production offer rules require " + ", ".join(missing))
        if self.enabled and self.approval_status != "approved":
            self.enabled = False
        return self


class PY15Config(StrictModel):
    ruleset_version: str = "py15-empty-production-v1"
    negotiation_rules: list[NegotiationRule] = Field(default_factory=list, max_length=MAX_RULES)
    offer_range_rules: list[OfferRangeRule] = Field(default_factory=list, max_length=MAX_RULES)
    concession_rules: list["ConcessionRule"] = Field(default_factory=list, max_length=MAX_RULES)
    allow_test_fixtures: bool = False
    governing_timezone: str | None = None
    software_version: str = "py15-phase1"
    configuration_name: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None

    @model_validator(mode="before")
    @classmethod
    def enforce_config_bounds(cls, data: Any) -> Any:
        return bounded_request(data)

    @field_validator("governing_timezone")
    @classmethod
    def valid_governing_timezone(cls, value):
        if value is not None:
            stripped = value.strip()
            if not stripped:
                raise ValueError("invalid_governing_timezone")
            try:
                ZoneInfo(stripped)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("invalid_governing_timezone") from exc
            return stripped
        return value

    @model_validator(mode="after")
    def unique_rule_ids(self):
        ids = [rule.rule_id for rule in self.negotiation_rules + self.offer_range_rules + self.concession_rules]
        if len(ids) != len(set(ids)):
            raise ValueError("rule IDs must be unique across negotiation and offer-range rules")
        return self


class NegotiationAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment_id: UUID = Field(default_factory=uuid4)
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    claim_id: str | None = None
    claim_number: str | None = None
    provider_id: str | None = None
    tenant_reference: str | None = None
    payer_entity_reference: str | None = None
    negotiation_history: list["NegotiationEvent"] = Field(default_factory=list)
    counteroffer: "CounterofferRequest | None" = None
    proposed_concession: "ConcessionRequest | None" = None
    human_approved_offer: "HumanApprovedOffer | None" = None
    py05_qpa_context: QPAValidationOutput | None = None
    py07_eligibility_context: EligibilityAssessmentResponse | None = None
    py08_deadline_context: DeadlineAssessmentResponse | None = None
    py11_batching_context: BatchAssessmentResponse | None = None
    py12_financial_context: FinancialAssessmentResponse | None = None
    py13_triage_context: TriageAssessmentResponse | None = None
    py14_similar_dispute_context: SimilarDisputeContext | None = None

    @model_validator(mode="before")
    @classmethod
    def enforce_request_bounds(cls, data: Any) -> Any:
        return bounded_request(data)

    @field_validator("assessment_timestamp")
    @classmethod
    def timestamp_aware(cls, value):
        return _validate_aware_datetime(value, field_label="assessment_timestamp")

    @model_validator(mode="after")
    def validate_upstream_identity(self):
        for field_name in ("py07_eligibility_context", "py08_deadline_context", "py11_batching_context", "py12_financial_context", "py13_triage_context"):
            context = getattr(self, field_name)
            if context is not None and context.dispute_id != self.dispute_id:
                raise ValueError(f"{field_name}.dispute_id must match dispute_id")
        if self.py05_qpa_context is not None and self.claim_number and self.py05_qpa_context.claim_number != self.claim_number:
            raise ValueError("PY-05 claim_number must match claim_number")
        if (
            self.py14_similar_dispute_context is not None
            and self.tenant_reference
            and self.py14_similar_dispute_context.tenant_reference
            and self.py14_similar_dispute_context.tenant_reference != self.tenant_reference
        ):
            raise ValueError("py14_similar_dispute_context.tenant_reference must match tenant_reference")
        event_ids = [item.event_id for item in self.negotiation_history]
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("negotiation event IDs must be unique")
        if any(item.timestamp > self.assessment_timestamp for item in self.negotiation_history):
            raise ValueError("negotiation history cannot contain future events")
        if any(a.timestamp > b.timestamp for a, b in zip(self.negotiation_history, self.negotiation_history[1:])):
            raise ValueError("negotiation history must be chronological and is never reordered")
        if any(a.round_number > b.round_number for a, b in zip(self.negotiation_history, self.negotiation_history[1:])):
            raise ValueError("negotiation round numbers cannot move backwards")
        if any(item.approved_at and item.approved_at > self.assessment_timestamp for item in self.negotiation_history):
            raise ValueError("historical approval timestamps cannot be after assessment_timestamp")
        if self.counteroffer and self.counteroffer.timestamp > self.assessment_timestamp:
            raise ValueError("counteroffer timestamp cannot be after assessment_timestamp")
        if self.negotiation_history and self.counteroffer and self.counteroffer.round_number < self.negotiation_history[-1].round_number:
            raise ValueError("counteroffer round number cannot precede the latest history round")
        if self.human_approved_offer and self.human_approved_offer.approved_at > self.assessment_timestamp:
            raise ValueError("human approved offer timestamp cannot be after assessment_timestamp")
        return self


class StrategyFactor(StrictModel):
    factor: str
    source_agent: AgentName | Literal["PY-15"]
    source_reference: str
    observed_value: str
    interpretation: str


class OfferRange(StrictModel):
    status: Literal["AVAILABLE", "NOT_CONFIGURED", "UNAVAILABLE"]
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    authorized_maximum_amount: Decimal | None = None
    currency: str | None = None
    range_rule_id: str | None = None
    range_rule_version: str | None = None
    source_reference: str | None = None
    authority_reference: str | None = None
    exposure_basis: str | None = None
    py12_exposure_amount: Decimal | None = None
    approval_status: Literal["NOT_APPROVED"] = "NOT_APPROVED"
    missing_information: list[str] = Field(default_factory=list)
    explanation: str


class InitialOfferRecommendation(StrictModel):
    status: Literal["AVAILABLE", "NOT_CONFIGURED", "UNAVAILABLE"]
    recommended_amount: Decimal | None = None
    currency: str | None = None
    source_reference: str | None = None
    approval_status: Literal["NOT_APPROVED"] = "NOT_APPROVED"
    explanation: str


class CounterofferEvaluation(StrictModel):
    status: Literal["EVALUATED", "UNAVAILABLE"]
    round_id: str
    round_number: int
    timestamp: datetime
    source_actor: str | None = None
    supporting_references: list[str] = Field(default_factory=list)
    provider_counteroffer: Decimal
    previous_payer_offer: Decimal | None
    currency: str
    difference_provider_minus_payer: Decimal | None
    py12_exposure_basis: str | None = None
    py12_exposure_amount: Decimal | None = None
    within_configured_limits: bool | None
    may_consider_another_counteroffer: bool | None
    escalation_required: bool
    human_review_required: bool = True
    missing_information: list[str] = Field(default_factory=list)
    explanation: str


class ConcessionAssessment(StrictModel):
    status: Literal["EVALUATED", "UNAVAILABLE"]
    proposed_amount: Decimal
    currency: str
    recommended_amount: Decimal | None
    permitted_limit: Decimal | None
    authorized_limit: Decimal | None
    py12_exposure_basis: str | None = None
    py12_exposure_amount: Decimal | None = None
    permitted: bool | None
    within_authority: bool | None
    approved_amount: Decimal | None = None
    approval_status: Literal["NOT_APPROVED"] = "NOT_APPROVED"
    rule_id: str | None = None
    rule_version: str | None = None
    source_reference: str | None = None
    human_review_required: bool = True
    escalation_required: bool
    missing_information: list[str] = Field(default_factory=list)
    explanation: str


class HumanApprovedOffer(StrictModel):
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    approved_by: str = Field(min_length=1)
    approved_at: datetime
    approval_reference: str = Field(min_length=1)

    @field_validator("amount", mode="before")
    @classmethod
    def approved_amount_valid(cls, value):
        return _validate_nonnegative_decimal(value, field_label="approved amount")

    @field_validator("currency")
    @classmethod
    def approved_currency(cls, value):
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value

    @field_validator("approved_at")
    @classmethod
    def approval_time_aware(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("approved_at must include a timezone offset")
        return value


class ScenarioOption(StrEnum):
    ACCEPT_PROPOSED_SETTLEMENT = "ACCEPT_PROPOSED_SETTLEMENT"
    CONTINUE_NEGOTIATION = "CONTINUE_NEGOTIATION"
    PROCEED_TO_NEXT_IDR_STAGE = "PROCEED_TO_NEXT_IDR_STAGE"
    CORRECT_OR_REPROCESS = "CORRECT_OR_REPROCESS"
    WITHDRAW_OR_CLOSE = "WITHDRAW_OR_CLOSE"


class ScenarioComparison(StrictModel):
    option: ScenarioOption
    status: Literal["AVAILABLE", "UNAVAILABLE"]
    py12_scenarios: list[ScenarioResult] = Field(default_factory=list)
    currency: str | None = None
    explanation: str
    operational_consideration: str


class CommunicationFact(StrictModel):
    source_agent: AgentName
    source_reference: str
    factual_statement: str


class NegotiationCommunicationDraft(StrictModel):
    factual_evidence: list[CommunicationFact] = Field(default_factory=list)
    suggested_talking_points: list[str] = Field(default_factory=list)
    draft_rationale: list[str] = Field(default_factory=list)
    approval_status: Literal["NOT_APPROVED"] = "NOT_APPROVED"
    send_authorized: Literal[False] = False


class NegotiationAssessmentResponse(StrictModel):
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    assessment_timestamp: datetime
    recommendation_status: Literal["RECOMMENDED", "NO_RECOMMENDATION", "REVIEW_REQUIRED", "VALIDATION_ERROR"]
    should_consider_negotiating: bool | None
    strategy: StrategyClass
    strategy_rule_id: str | None
    strategy_rule_version: str | None
    strategy_rule_source_reference: str | None
    rationale: list[str]
    factors: list[StrategyFactor]
    offer_range: OfferRange
    initial_offer_recommendation: InitialOfferRecommendation
    counteroffer_evaluation: CounterofferEvaluation | None
    concession_assessment: ConcessionAssessment | None
    negotiation_history: list[NegotiationEvent]
    human_approved_offer: HumanApprovedOffer | None
    scenario_comparisons: list[ScenarioComparison]
    communication_draft: NegotiationCommunicationDraft
    py05_qpa_context: QPAValidationOutput | None
    py07_eligibility_context: EligibilityAssessmentResponse | None
    py08_deadline_context: DeadlineAssessmentResponse | None
    py11_batching_context: BatchAssessmentResponse | None
    financial_context: FinancialAssessmentResponse | None
    py13_triage_context: TriageAssessmentResponse | None
    py14_similar_dispute_context: SimilarDisputeContext | None = None
    prediction_status: Literal["AVAILABLE_FROM_PY12", "UNAVAILABLE", "INVALID_UPSTREAM"]
    prediction: PredictionInput | None
    human_review_required: bool
    human_review_reasons: list[str]
    escalation_required: bool
    escalation_reasons: list[str]
    next_actions: list[str]
    missing_information: list[str]
    applicable_rule_versions: list[str] = Field(default_factory=list)
    warnings: list[str]
    ruleset_version: str
    software_version: str
    approval_status: Literal["NOT_APPROVED"] = "NOT_APPROVED"
    execution_authorized: Literal[False] = False
    is_settlement_approved: Literal[False] = False
    is_offer_submitted: Literal[False] = False
    is_idr_submitted: Literal[False] = False
    payment_authorized: Literal[False] = False
    validation_errors: list[str] = Field(default_factory=list)
    configuration_governance: dict[str, Any] | None = None


NegotiationAssessmentRequest.model_rebuild()
