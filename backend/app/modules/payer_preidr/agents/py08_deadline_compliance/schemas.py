"""Pydantic v2 contracts for deadline events, rules, and assessments."""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EventType(StrEnum):
    SERVICE_DATE = "service_date"
    INITIAL_PAYMENT_DATE = "initial_payment_date"
    CLAIM_DENIAL_DATE = "claim_denial_date"
    REMITTANCE_NOTICE_DATE = "remittance_notice_date"
    OPEN_NEGOTIATION_NOTICE_SENT_DATE = "open_negotiation_notice_sent_date"
    OPEN_NEGOTIATION_NOTICE_RECEIVED_DATE = "open_negotiation_notice_received_date"
    OPEN_NEGOTIATION_START_DATE = "open_negotiation_start_date"
    OPEN_NEGOTIATION_END_DATE = "open_negotiation_end_date"
    NEGOTIATION_RESOLUTION_DATE = "negotiation_resolution_date"
    IDR_INITIATION_DATE = "idr_initiation_date"
    IDR_SUBMISSION_DATE = "idr_submission_date"
    IDR_DETERMINATION_DATE = "idr_determination_date"
    CUSTOM = "custom"


class EventAvailability(StrEnum):
    AVAILABLE = "available"
    MISSING = "missing"
    CONFLICT = "conflict"
    INVALID = "invalid"


class RuleApprovalStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REVOKED = "revoked"


class CalculationMode(StrEnum):
    CALENDAR_DAYS = "calendar_days"
    BUSINESS_DAYS = "business_days"


class StartDateSemantics(StrEnum):
    INCLUDE = "include"
    EXCLUDE = "exclude"


class AdjustmentHandling(StrEnum):
    NONE = "none"
    ADD_APPROVED_DAYS = "add_approved_days"
    PAUSE_APPROVED_INTERVALS = "pause_approved_intervals"


class AdjustmentKind(StrEnum):
    EXTENSION = "extension"
    PAUSE = "pause"


class AdjustmentApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class DeadlineStatus(StrEnum):
    ON_TRACK = "ON_TRACK"
    APPROACHING = "APPROACHING"
    DUE = "DUE"
    OVERDUE = "OVERDUE"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class AssessmentStatus(StrEnum):
    ON_TRACK = "ON_TRACK"
    RISK = "RISK"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DateEvent(StrictModel):
    event_type: EventType
    event_date: date | None = None
    event_timestamp: datetime | None = None
    availability: EventAvailability = EventAvailability.MISSING
    source_reference: str | None = None
    observed_at: datetime | None = None
    timezone_name: str | None = None
    evidence_references: list[str] = Field(default_factory=list)
    validation_message: str | None = None

    @field_validator("event_timestamp", "observed_at")
    @classmethod
    def datetimes_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("timestamps must include a timezone offset")
        return value

    @field_validator("timezone_name")
    @classmethod
    def validate_timezone_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("timezone_name must be a valid IANA timezone") from exc
        return value

    @model_validator(mode="after")
    def validate_event_availability(self) -> DateEvent:
        has_value = self.event_date is not None or self.event_timestamp is not None
        if self.availability == EventAvailability.AVAILABLE and not has_value:
            raise ValueError("available events require event_date or event_timestamp")
        if self.availability != EventAvailability.AVAILABLE and has_value:
            raise ValueError("non-available events cannot contain a single event date")
        self.evidence_references = list(dict.fromkeys(
            value.strip() for value in self.evidence_references if value.strip()
        ))
        return self


class ExtensionPauseRecord(StrictModel):
    record_id: str = Field(min_length=1)
    kind: AdjustmentKind
    approval_status: AdjustmentApprovalStatus
    source_reference: str = Field(min_length=1)
    rule_ids: list[str] = Field(default_factory=list)
    start_date: date | None = None
    end_date: date | None = None
    duration_days: int | None = Field(default=None, ge=1)
    evidence_references: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_adjustment(self) -> ExtensionPauseRecord:
        if self.kind == AdjustmentKind.PAUSE:
            if self.start_date is None or self.end_date is None:
                raise ValueError("pause records require start_date and end_date")
            if self.end_date < self.start_date:
                raise ValueError("pause end_date must not precede start_date")
        elif self.duration_days is None:
            raise ValueError("extension records require duration_days")
        self.evidence_references = list(dict.fromkeys(
            value.strip() for value in self.evidence_references if value.strip()
        ))
        self.rule_ids = list(dict.fromkeys(value.strip() for value in self.rule_ids if value.strip()))
        return self


class DeadlineRule(StrictModel):
    rule_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    rule_version: str = Field(min_length=1)
    approval_status: RuleApprovalStatus = RuleApprovalStatus.DRAFT
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    effective_date_basis: EventType | None = None
    applicability_event: EventType | None = None
    applicability_from: date | None = None
    applicability_to: date | None = None
    date_basis: EventType
    required_events: list[EventType] = Field(default_factory=list)
    duration_days: int = Field(ge=1)
    calculation_mode: CalculationMode = CalculationMode.CALENDAR_DAYS
    start_date_semantics: StartDateSemantics = StartDateSemantics.EXCLUDE
    holiday_calendar_reference: str | None = None
    adjustment_handling: AdjustmentHandling = AdjustmentHandling.NONE
    enabled: bool = False
    human_review_required: bool = True
    fixture_only: bool = False
    owner: str | None = None
    approver: str | None = None

    @model_validator(mode="after")
    def validate_rule(self) -> DeadlineRule:
        for start, end, label in (
            (self.effective_from, self.effective_to, "effective"),
            (self.applicability_from, self.applicability_to, "applicability"),
        ):
            if start and end and end < start:
                raise ValueError(f"{label}_to must be on or after {label}_from")
        if (self.applicability_from or self.applicability_to) and self.applicability_event is None:
            raise ValueError("applicability windows require an applicability_event")
        if self.approval_status == RuleApprovalStatus.APPROVED and not self.fixture_only:
            missing_governance = []
            if not self.owner or not self.approver:
                missing_governance.append("owner and approver")
            if not self.source_pinpoint:
                missing_governance.append("source_pinpoint")
            if self.effective_from is None:
                missing_governance.append("effective_from")
            if missing_governance:
                raise ValueError(
                    "approved production rules require " + ", ".join(missing_governance)
                )
        if self.enabled and self.approval_status != RuleApprovalStatus.APPROVED:
            self.enabled = False
        if self.calculation_mode == CalculationMode.BUSINESS_DAYS and not self.holiday_calendar_reference:
            raise ValueError("business-day rules require a holiday_calendar_reference")
        return self


class DeadlineAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID = Field(default_factory=uuid4)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    events: list[DateEvent] = Field(default_factory=list)
    extensions_and_pauses: list[ExtensionPauseRecord] = Field(default_factory=list)
    jurisdiction_context: dict[str, Any] = Field(default_factory=dict)
    plan_context: dict[str, Any] = Field(default_factory=dict)
    py07_context: dict[str, Any] | None = None
    requested_ruleset_version: str | None = None

    @field_validator("assessment_timestamp")
    @classmethod
    def assessment_timestamp_must_be_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment_timestamp must include a timezone offset")
        return value


class DeadlineRuleConfig(StrictModel):
    ruleset_version: str = "py08-empty-production-v1"
    rules: list[DeadlineRule] = Field(default_factory=list)
    allow_test_fixtures: bool = False
    approaching_within_days: int | None = Field(default=None, ge=0)
    holiday_calendars: dict[str, list[date]] = Field(default_factory=dict)
    weekend_weekdays: list[int] = Field(default_factory=lambda: [5, 6])
    software_version: str = "py08-phase1"

    @field_validator("weekend_weekdays")
    @classmethod
    def validate_weekdays(cls, values: list[int]) -> list[int]:
        if any(value < 0 or value > 6 for value in values):
            raise ValueError("weekend weekdays must be integers from 0 (Monday) to 6 (Sunday)")
        if len(set(values)) == 7:
            raise ValueError("a business calendar must contain at least one working weekday")
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def consistent_rule_definitions(self) -> DeadlineRuleConfig:
        definitions = {}
        for rule in self.rules:
            key = (rule.rule_id, rule.rule_version)
            definition = rule.model_dump(mode="json")
            if key in definitions and definitions[key] != definition:
                raise ValueError("a rule ID/version cannot have inconsistent definitions")
            definitions[key] = definition
        return self


class DeadlineResult(StrictModel):
    rule_id: str | None = None
    rule_version: str | None = None
    source_reference: str | None = None
    status: DeadlineStatus
    triggering_event: EventType | None = None
    trigger_date: date | None = None
    calculated_due_date: date | None = None
    days_remaining: int | None = None
    days_overdue: int | None = None
    # Retain the source basis when adapting CRM deadline results. This does not
    # authorize a calendar or recalculate any trusted deadline.
    day_count_basis: Literal["calendar_days", "business_days"] = "calendar_days"
    calculation_explanation: str
    missing_events: list[EventType] = Field(default_factory=list)
    conflicting_events: list[EventType] = Field(default_factory=list)
    invalid_events: list[EventType] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    human_review_required: bool = True
    review_reason_codes: list[str] = Field(default_factory=list)


class DeadlineAssessmentResponse(StrictModel):
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    overall_assessment_status: AssessmentStatus
    deadline_results: list[DeadlineResult] = Field(default_factory=list)
    missing_event_information: list[EventType] = Field(default_factory=list)
    conflicting_event_information: list[EventType] = Field(default_factory=list)
    invalid_event_information: list[EventType] = Field(default_factory=list)
    compliance_risk_flags: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    human_review_required: bool
    review_reason_codes: list[str] = Field(default_factory=list)
    assessment_timestamp: datetime
    ruleset_version: str
    software_version: str
    is_legal_determination: Literal[False] = False
    validation_errors: list[str] = Field(default_factory=list)

    @field_validator("assessment_timestamp")
    @classmethod
    def assessment_timestamp_must_be_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment_timestamp must include a timezone offset")
        return value
