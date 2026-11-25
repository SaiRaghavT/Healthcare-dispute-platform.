"""Typed Pydantic upstream contract models consumed by PY-13, PY-15, and PY-16.

Adapts target branch PY-05, PY-07, and PY-08 workflow outputs without duplicating
those implemented agents.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _StrictContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- PY-05 Contract ---
DEFAULT_PY05_RULE_VERSION = "py05-qpa-v1"


class QPAEvidenceVerificationStatus(BaseModel):
    status: Literal["unavailable"] = "unavailable"
    message: str = "No evidence lookup interface is configured; references are not verified."


class QPAFinding(BaseModel):
    code: str
    status: Literal["fail", "unknown", "conflict"]
    message: str
    evidence_refs: list[str] = Field(default_factory=list)


class QPAValidationOutput(BaseModel):
    agent_id: Literal["PY-05"] = "PY-05"
    agent_name: Literal["QPA Validation"] = "QPA Validation"
    status: Literal["pass", "fail", "unknown", "conflict"]
    claim_number: str
    validated_qpa: Decimal | None = Field(default=None, ge=0)
    findings: list[QPAFinding] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    evidence_verification: QPAEvidenceVerificationStatus = Field(
        default_factory=QPAEvidenceVerificationStatus
    )
    human_review_required: bool = False
    rule_version: str = Field(
        default=DEFAULT_PY05_RULE_VERSION, min_length=1, max_length=64
    )
    validation_scope: Literal["data_quality_only"] = "data_quality_only"

    @field_validator("rule_version")
    @classmethod
    def normalize_output_rule_version(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("rule_version must not be blank")
        return value

    @model_validator(mode="after")
    def enforce_review_for_exceptions(self):
        if self.status != "pass" and self.validated_qpa is not None:
            raise ValueError("validated_qpa must be omitted unless status is pass")
        if self.status != "pass" or self.evidence_refs:
            self.human_review_required = True
        return self


# --- PY-07 Contract ---
class EligibilityStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class EligibilityRuleResultStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class EligibilityFinding(_StrictContractModel):
    code: str
    status: EligibilityStatus
    explanation: str
    rule_id: str | None = None
    evidence_references: list[str] = Field(default_factory=list)


class RuleEvaluationResult(_StrictContractModel):
    rule_id: str
    rule_version: str
    source_reference: str
    status: EligibilityRuleResultStatus
    explanation: str
    fact_paths: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    conflicting_information: list[str] = Field(default_factory=list)
    human_review_required: bool = True


class EligibilityAssessmentResponse(_StrictContractModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID
    correlation_id: str = Field(min_length=1)
    assessment_status: EligibilityStatus
    potential_federal_idr_eligibility: bool | None
    human_review_required: bool
    findings: list[EligibilityFinding] = Field(default_factory=list)
    rule_evaluations: list[RuleEvaluationResult] = Field(default_factory=list)
    rule_references: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    conflicting_information: list[str] = Field(default_factory=list)
    review_reason_codes: list[str] = Field(default_factory=list)
    ruleset_version: str
    assessment_timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    is_legal_determination: Literal[False] = False
    validation_errors: list[str] = Field(default_factory=list)


# --- PY-08 Contract ---
class DeadlineEventType(StrEnum):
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


class DeadlineStatus(StrEnum):
    ON_TRACK = "ON_TRACK"
    APPROACHING = "APPROACHING"
    DUE = "DUE"
    OVERDUE = "OVERDUE"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class DeadlineAssessmentStatus(StrEnum):
    ON_TRACK = "ON_TRACK"
    RISK = "RISK"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class DeadlineResult(_StrictContractModel):
    rule_id: str | None = None
    rule_version: str | None = None
    source_reference: str | None = None
    status: DeadlineStatus
    triggering_event: DeadlineEventType | str | None = None
    trigger_date: date | None = None
    calculated_due_date: date | None = None
    days_remaining: int | None = None
    days_overdue: int | None = None
    day_count_basis: Literal["calendar_days", "business_days"] = "calendar_days"
    calculation_explanation: str
    missing_events: list[DeadlineEventType | str] = Field(default_factory=list)
    conflicting_events: list[DeadlineEventType | str] = Field(default_factory=list)
    invalid_events: list[DeadlineEventType | str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    human_review_required: bool = True
    review_reason_codes: list[str] = Field(default_factory=list)


class DeadlineAssessmentResponse(_StrictContractModel):
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    overall_assessment_status: DeadlineAssessmentStatus
    deadline_results: list[DeadlineResult] = Field(default_factory=list)
    missing_event_information: list[DeadlineEventType | str] = Field(default_factory=list)
    conflicting_event_information: list[DeadlineEventType | str] = Field(default_factory=list)
    invalid_event_information: list[DeadlineEventType | str] = Field(default_factory=list)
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
