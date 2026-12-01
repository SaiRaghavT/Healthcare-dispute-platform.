"""Typed, non-persistent PY-08 event preparation and lifecycle contracts."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import Field, StrictBool, field_validator, model_validator

from .schemas import (
    DeadlineAssessmentRequest,
    DeadlineAssessmentResponse,
    DeadlineResult,
    EventAvailability,
    EventType,
    ExtensionPauseRecord,
    StrictModel,
)


class EventSourceStatus(StrEnum):
    AVAILABLE = "available"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    CONFLICT = "conflict"


class DeadlineLifecycleStatus(StrEnum):
    PENDING = "PENDING"
    MET = "MET"
    MISSED = "MISSED"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class DeadlineEventScope(StrictModel):
    dispute_id: UUID
    claim_id: UUID
    claim_number: str = Field(min_length=1)
    line_id: UUID | None = None
    negotiation_cycle_id: str | None = Field(default=None, min_length=1)


class EventSourceCoverage(StrictModel):
    source: Literal["canonical_dispute", "canonical_claim", "canonical_line", "negotiation", "payment"]
    status: EventSourceStatus
    complete: StrictBool = False
    covered_through: datetime | None = None
    source_reference: str | None = Field(default=None, min_length=1)
    evidence_references: list[str] = Field(default_factory=list)
    reason: str | None = None

    @model_validator(mode="after")
    def complete_means_available(self):
        self.evidence_references = list(dict.fromkeys(
            reference.strip() for reference in self.evidence_references if reference.strip()
        ))
        if self.complete and self.status != EventSourceStatus.AVAILABLE:
            raise ValueError("only an available source can be complete")
        if self.covered_through is not None and (
            self.covered_through.tzinfo is None or self.covered_through.utcoffset() is None
        ):
            raise ValueError("source coverage time must include an offset")
        if self.complete and (
            not self.source_reference or not self.evidence_references or self.covered_through is None
        ):
            raise ValueError("complete source coverage requires a dated snapshot reference and evidence")
        return self


_NEGOTIATION_EVENT_TYPES = {
    EventType.OPEN_NEGOTIATION_NOTICE_SENT_DATE,
    EventType.OPEN_NEGOTIATION_NOTICE_RECEIVED_DATE,
    EventType.OPEN_NEGOTIATION_START_DATE,
    EventType.OPEN_NEGOTIATION_END_DATE,
    EventType.NEGOTIATION_RESOLUTION_DATE,
    EventType.IDR_INITIATION_DATE,
    EventType.IDR_SUBMISSION_DATE,
    EventType.IDR_DETERMINATION_DATE,
}


class NegotiationEventRecord(StrictModel):
    record_id: str = Field(min_length=1)
    scope: DeadlineEventScope
    event_type: EventType
    event_date: date | None = None
    event_timestamp: datetime | None = None
    timezone_name: str | None = None
    availability: EventAvailability = EventAvailability.AVAILABLE
    source_system: str = Field(min_length=1)
    source_reference: str = Field(min_length=1)
    observed_at: datetime | None = None
    evidence_references: list[str] = Field(default_factory=list)

    @field_validator("event_timestamp", "observed_at")
    @classmethod
    def aware_timestamp(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("event timestamps must include an offset")
        return value

    @field_validator("timezone_name")
    @classmethod
    def valid_timezone(cls, value):
        if value is not None:
            ZoneInfo(value)
        return value

    @model_validator(mode="after")
    def actual_scoped_event(self):
        if self.event_type not in _NEGOTIATION_EVENT_TYPES:
            raise ValueError("negotiation records require an explicit negotiation milestone")
        if not self.scope.negotiation_cycle_id:
            raise ValueError("negotiation records require an explicit cycle identity")
        has_time = self.event_date is not None or self.event_timestamp is not None
        if self.availability == EventAvailability.AVAILABLE and not has_time:
            raise ValueError("available negotiation events require an event date or timestamp")
        if self.availability != EventAvailability.AVAILABLE and has_time:
            raise ValueError("unavailable negotiation events cannot contain a selected time")
        self.evidence_references = list(dict.fromkeys(
            reference.strip() for reference in self.evidence_references if reference.strip()
        ))
        return self


class PaymentEventRecord(StrictModel):
    record_id: str = Field(min_length=1)
    scope: DeadlineEventScope
    role: Literal["initial_payment", "additional_payment", "denial", "remittance"]
    completion_status: Literal["confirmed", "pending", "reversed", "unknown"]
    event_date: date | None = None
    event_timestamp: datetime | None = None
    timezone_name: str | None = None
    source_system: str = Field(min_length=1)
    source_reference: str = Field(min_length=1)
    observed_at: datetime | None = None
    evidence_references: list[str] = Field(default_factory=list)

    @field_validator("event_timestamp", "observed_at")
    @classmethod
    def aware_timestamp(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("event timestamps must include an offset")
        return value

    @field_validator("timezone_name")
    @classmethod
    def valid_timezone(cls, value):
        if value is not None:
            ZoneInfo(value)
        return value

    @field_validator("evidence_references")
    @classmethod
    def clean_evidence(cls, values):
        return list(dict.fromkeys(reference.strip() for reference in values if reference.strip()))

    @property
    def event_type(self) -> EventType | None:
        return {
            "initial_payment": EventType.INITIAL_PAYMENT_DATE,
            "denial": EventType.CLAIM_DENIAL_DATE,
            "remittance": EventType.REMITTANCE_NOTICE_DATE,
        }.get(self.role)

    @model_validator(mode="after")
    def confirmed_event_has_time(self):
        if self.completion_status == "confirmed" and self.event_type is not None:
            if self.event_date is None and self.event_timestamp is None:
                raise ValueError("confirmed payment milestones require an event date or timestamp")
        return self


class ScopedDeadlineAdjustment(StrictModel):
    scope: DeadlineEventScope
    adjustment: ExtensionPauseRecord


class PreparedDeadlineEvent(StrictModel):
    event_type: EventType
    scope: DeadlineEventScope
    record_ids: list[str] = Field(min_length=1)
    event_date: date | None = None
    event_timestamp: datetime | None = None
    normalized_timestamp: datetime | None = None
    original_timezone: str | None = None
    timezone_name: str | None = None
    availability: EventAvailability
    source_systems: list[str] = Field(min_length=1)
    source_references: list[str] = Field(min_length=1)
    observed_at: datetime | None = None
    evidence_references: list[str] = Field(default_factory=list)
    source_records: list[dict] = Field(default_factory=list)
    reason: str | None = None


class PreparationIssue(StrictModel):
    code: str
    message: str
    source: str | None = None
    record_id: str | None = None
    event_type: EventType | None = None
    negotiation_cycle_id: str | None = None


class PreparedDeadlineCycle(StrictModel):
    scope: DeadlineEventScope
    negotiation_cycle_id: str | None = None
    request: DeadlineAssessmentRequest
    status: Literal["READY", "UNKNOWN", "CONFLICT"]
    events: list[PreparedDeadlineEvent] = Field(default_factory=list)
    source_coverage: list[EventSourceCoverage] = Field(default_factory=list)
    issues: list[PreparationIssue] = Field(default_factory=list)
    governing_timezone: str | None = None


class DeadlineEventPreparationResult(StrictModel):
    scope: DeadlineEventScope
    status: Literal["READY", "UNKNOWN", "CONFLICT"]
    cycles: list[PreparedDeadlineCycle] = Field(default_factory=list)
    source_coverage: list[EventSourceCoverage] = Field(default_factory=list)
    issues: list[PreparationIssue] = Field(default_factory=list)
    unmapped_source_records: list[dict] = Field(default_factory=list)


class DeadlineMilestone(StrictModel):
    milestone_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    completion_event_type: EventType


class CalendarVersionReference(StrictModel):
    calendar_id: str = Field(min_length=1)
    version: str = Field(min_length=1)


class AdjustmentProvenance(StrictModel):
    record_id: str
    source_reference: str
    evidence_references: list[str] = Field(default_factory=list)


class DeadlineLifecycleResult(StrictModel):
    milestone_id: str
    rule_id: str
    rule_version: str | None = None
    ruleset_version: str
    status: DeadlineLifecycleStatus
    completion_event_type: EventType
    due_date: date | None = None
    completed_date: date | None = None
    completed_at: datetime | None = None
    evidence_references: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    governing_timezone: str | None = None
    calendar_versions: list[CalendarVersionReference] = Field(default_factory=list)
    adjustments: list[AdjustmentProvenance] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)
    human_review_required: StrictBool = True


class DeadlineLifecycleAssessment(StrictModel):
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    claim_id: UUID
    line_id: UUID | None = None
    negotiation_cycle_id: str | None = None
    assessment_timestamp: datetime
    overall_status: DeadlineLifecycleStatus
    results: list[DeadlineLifecycleResult] = Field(default_factory=list)
    issues: list[PreparationIssue] = Field(default_factory=list)

    @field_validator("assessment_timestamp")
    @classmethod
    def aware_assessment_timestamp(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment timestamp must include an offset")
        return value


def find_deadline_result(
    response: DeadlineAssessmentResponse,
    rule_id: str,
) -> DeadlineResult | None:
    matches = [result for result in response.deadline_results if result.rule_id == rule_id]
    return matches[0] if len(matches) == 1 else None
