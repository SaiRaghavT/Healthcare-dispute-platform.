"""Strict Pydantic v2 contracts for PY-11 batch assessment."""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
import math
import re
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# Computational safeguards, never regulatory limits or approved batch counts.
MAX_REQUEST_LINE_ITEMS = 200
MAX_REQUEST_BYTES = 1_000_000
MAX_REQUEST_NODES = 100_000
MAX_IDENTIFIER_LENGTH = 256


def validate_identifier(value: str) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > MAX_IDENTIFIER_LENGTH
            or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError('invalid_identifier')
    return value


def revalidate(model, value):
    """Reconstruct mutable typed inputs, including every nested model."""
    if isinstance(value, model):
        bounded_request(dict(value))  # Check budgets before recursively copying typed metadata.
        value = value.model_dump(mode='python')
    return model.model_validate(value)


def bounded_request(data):
    if not isinstance(data, dict):
        return data
    lines = data.get('line_items')
    if isinstance(lines, (list, tuple)) and len(lines) > MAX_REQUEST_LINE_ITEMS:
        raise ValueError('request_line_limit_exceeded')
    pending, nodes, size = [data], 0, 0
    while pending:
        value = pending.pop()
        nodes += 1
        if nodes > MAX_REQUEST_NODES:
            raise ValueError('request_structure_limit_exceeded')
        if isinstance(value, BaseModel):
            pending.append(dict(value))
        elif isinstance(value, dict):
            if len(value)*2 + len(pending) > MAX_REQUEST_NODES:
                raise ValueError('request_structure_limit_exceeded')
            if any(not isinstance(key, str) for key in value):
                raise ValueError('request_metadata_keys_must_be_strings')
            pending.extend(value.keys())
            pending.extend(value.values())
            size += len(value)*4
        elif isinstance(value, (list, tuple)):
            if len(value) + len(pending) > MAX_REQUEST_NODES:
                raise ValueError('request_structure_limit_exceeded')
            pending.extend(value)
            size += len(value)*2
        elif isinstance(value, str):
            if len(value) > MAX_REQUEST_BYTES:
                raise ValueError('request_size_limit_exceeded')
            size += len(value.encode('utf-8')) + 2
        elif value is None or isinstance(value, (bool, int, float, date, UUID)):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError('request_metadata_must_be_finite')
            size += len(str(value)) + 2
        else:
            raise ValueError('unsupported_request_metadata_type')
        if size > MAX_REQUEST_BYTES:
            raise ValueError('request_size_limit_exceeded')
    return data


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FactAvailability(StrEnum):
    AVAILABLE = "available"
    MISSING = "missing"
    CONFLICT = "conflict"


class RuleApprovalStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REVOKED = "revoked"


class AssessmentStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class FindingStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class CompatibilityField(StrEnum):
    ENCOUNTER_ID = "encounter_id"
    SERVICE_CODE = "service_code"
    PROVIDER_ID = "provider_id"
    SPECIALTY = "specialty"
    SERVICE_DATE = "service_date"
    CLAIM_REFERENCE = "claim_reference"


class CompatibilityMode(StrEnum):
    MUST_MATCH = "must_match"
    ALLOWED_GROUP = "allowed_group"
    REQUIRE_PRESENT = "require_present"


class DuplicateHandling(StrEnum):
    EXCLUDE_CONFIRMED = "exclude_confirmed"
    FLAG_ONLY = "flag_only"
    EXCLUDE_POTENTIAL = "exclude_potential"


class OverflowHandling(StrEnum):
    SPLIT_GROUPS = "split_groups"
    LEAVE_OVERFLOW_UNASSIGNED = "leave_overflow_unassigned"


class ConflictHandling(StrEnum):
    EXCLUDE_CONFLICTING_ITEMS = "exclude_conflicting_items"
    REJECT_GROUP = "reject_group"


class ApplicabilityDateBasis(StrEnum):
    ASSESSMENT_DATE = "assessment_date"
    SERVICE_DATE = "service_date"


class FactValue(StrictModel):
    value: Any = None
    availability: FactAvailability = FactAvailability.MISSING
    source_reference: str | None = None
    observed_at: datetime | None = None
    evidence_references: list[str] = Field(default_factory=list)
    explanation: str | None = None

    @field_validator("observed_at")
    @classmethod
    def observed_at_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("observed_at must include a timezone offset")
        return value

    @model_validator(mode="after")
    def validate_availability(self) -> FactValue:
        if self.availability == FactAvailability.AVAILABLE and isinstance(self.value, str) and not self.value.strip():
            self.value = None
            self.availability = FactAvailability.MISSING
            self.explanation = self.explanation or 'A blank supplied fact is unavailable.'
        if self.availability == FactAvailability.AVAILABLE and self.value is None:
            raise ValueError("available facts must contain a value")
        if self.availability != FactAvailability.AVAILABLE and self.value is not None:
            raise ValueError("missing/conflicting facts must not contain a single value")
        self.evidence_references = list(dict.fromkeys(
            value.strip() for value in self.evidence_references if value.strip()
        ))
        return self


def missing_fact() -> FactValue:
    return FactValue(availability=FactAvailability.MISSING)


class LineItem(StrictModel):
    line_item_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    encounter_id: FactValue = Field(default_factory=missing_fact)
    service_code: FactValue = Field(default_factory=missing_fact)
    provider_id: FactValue = Field(default_factory=missing_fact)
    specialty: FactValue = Field(default_factory=missing_fact)
    service_date: FactValue = Field(default_factory=missing_fact)
    claim_reference: FactValue = Field(default_factory=missing_fact)
    source_references: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator('line_item_id')
    @classmethod
    def valid_line_identifier(cls, value):
        return validate_identifier(value)

    @field_validator('encounter_id', 'service_code', 'provider_id', 'specialty', 'claim_reference')
    @classmethod
    def string_identifier_facts(cls, value):
        if value.availability == FactAvailability.AVAILABLE:
            validate_identifier(value.value)
        return value

    @field_validator("service_date")
    @classmethod
    def service_date_value_must_be_date(cls, value: FactValue) -> FactValue:
        value = value.model_copy(deep=True)
        if value.availability == FactAvailability.AVAILABLE:
            if isinstance(value.value, datetime):
                if value.value.tzinfo is None or value.value.utcoffset() is None:
                    raise ValueError('service_date_timestamp_requires_offset_and_governing_timezone')
            elif isinstance(value.value, str):
                try:
                    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value.value):
                        value.value = date.fromisoformat(value.value)
                    elif re.match(r'^\d{4}-\d{2}-\d{2}T', value.value):
                        stamp = datetime.fromisoformat(value.value.replace('Z', '+00:00'))
                        if stamp.tzinfo is None or stamp.utcoffset() is None:
                            raise ValueError('service_date_timestamp_requires_offset')
                        value.value = stamp
                    else:
                        raise ValueError('noncanonical_date')
                except ValueError as exc:
                    raise ValueError("available service_date must be an ISO date") from exc
            elif not isinstance(value.value, date):
                raise ValueError("available service_date must be a date")
        return value

    @field_validator("source_references")
    @classmethod
    def normalize_source_references(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(value.strip() for value in values if value.strip()))


class BatchAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    assessment_id: UUID = Field(default_factory=uuid4)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    line_items: list[LineItem] = Field(min_length=1, max_length=MAX_REQUEST_LINE_ITEMS)
    py07_context: dict[str, Any] | None = None
    py08_context: dict[str, Any] | None = None
    py05_qpa_context: dict[str, Any] | None = None
    requested_rule_id: str | None = None
    jurisdiction_context: dict[str, Any] = Field(default_factory=dict)
    plan_context: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def request_resource_limits(cls, data):
        return bounded_request(data)

    @field_validator('dispute_id', 'correlation_id', 'requested_rule_id')
    @classmethod
    def valid_request_identifier(cls, value):
        return validate_identifier(value) if value is not None else value

    @field_validator("assessment_timestamp")
    @classmethod
    def assessment_timestamp_must_be_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment_timestamp must include a timezone offset")
        return value


class GroupingCriterion(StrictModel):
    field: CompatibilityField
    mode: CompatibilityMode
    allowed_value_groups: list[list[str]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_allowed_groups(self) -> GroupingCriterion:
        if self.mode == CompatibilityMode.ALLOWED_GROUP and not self.allowed_value_groups:
            raise ValueError("allowed_group criteria require configured allowed_value_groups")
        return self


class ExclusionCondition(StrictModel):
    field: CompatibilityField
    excluded_values: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)


class UpstreamRequirement(StrictModel):
    """Explicit configured criteria only; no implied eligibility policy."""
    source: Literal['PY-07', 'PY-08']
    allowed_statuses: tuple[str, ...] = Field(min_length=1)
    allowed_lifecycle_statuses: tuple[Literal['PENDING', 'MET', 'MISSED'], ...] = ()
    require_pathway: bool = False
    require_no_human_review: bool = False

    @model_validator(mode='after')
    def supported_requirements(self):
        statuses = {'PASS', 'FAIL'} if self.source == 'PY-07' else {'ON_TRACK', 'RISK'}
        if not set(self.allowed_statuses) <= statuses:
            raise ValueError('unknown/conflicting or unsupported upstream statuses cannot authorize grouping')
        if self.source == 'PY-07' and self.allowed_lifecycle_statuses:
            raise ValueError('PY-07 has no deadline lifecycle')
        if self.source == 'PY-08' and self.require_pathway:
            raise ValueError('PY-08 has no eligibility pathway')
        return self


class BatchingRule(StrictModel):
    rule_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    rule_version: str = Field(min_length=1)
    approval_status: RuleApprovalStatus = RuleApprovalStatus.DRAFT
    enabled: bool = False
    fixture_only: bool = False
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    applicability_date_basis: ApplicabilityDateBasis = ApplicabilityDateBasis.ASSESSMENT_DATE
    applicability_conditions: dict[str, Any] = Field(default_factory=dict)
    grouping_criteria: list[GroupingCriterion] = Field(min_length=1)
    exclusions: list[ExclusionCondition] = Field(default_factory=list)
    min_line_count: int = Field(default=1, ge=1)
    max_line_count: int = Field(default=100, ge=1)
    overflow_handling: OverflowHandling = OverflowHandling.LEAVE_OVERFLOW_UNASSIGNED
    duplicate_handling: DuplicateHandling = DuplicateHandling.FLAG_ONLY
    conflict_handling: ConflictHandling = ConflictHandling.EXCLUDE_CONFLICTING_ITEMS
    review_on_confirmed_duplicates: bool = True
    review_on_potential_duplicates: bool = True
    human_review_required: bool = True
    owner: str | None = None
    approver: str | None = None
    upstream_requirements: tuple[UpstreamRequirement, ...] = ()

    @field_validator('rule_id', 'rule_version')
    @classmethod
    def valid_rule_identifier(cls, value):
        return validate_identifier(value)

    @model_validator(mode="after")
    def validate_rule(self) -> BatchingRule:
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if self.max_line_count < self.min_line_count:
            raise ValueError("max_line_count must be greater than or equal to min_line_count")
        if self.approval_status == RuleApprovalStatus.APPROVED and not self.fixture_only:
            missing = []
            if not self.owner or not self.approver:
                missing.append("owner and approver")
            if not self.source_pinpoint:
                missing.append("source_pinpoint")
            if self.effective_from is None:
                missing.append("effective_from")
            if missing:
                raise ValueError("approved production rules require " + ", ".join(missing))
        if self.enabled and self.approval_status != RuleApprovalStatus.APPROVED:
            self.enabled = False
        return self


class BatchingConfig(StrictModel):
    configuration_name: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None
    ruleset_version: str = "py11-empty-production-v1"
    rules: list[BatchingRule] = Field(default_factory=list, max_length=100)
    allow_test_fixtures: bool = False
    software_version: str = "py11-phase1"
    governing_timezone: str | None = None

    @model_validator(mode='before')
    @classmethod
    def config_resource_limits(cls, data):
        return bounded_request(data)

    @field_validator('governing_timezone')
    @classmethod
    def explicit_governing_timezone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError('invalid_governing_timezone') from exc
        return value


class CompatibilityResult(StrictModel):
    field: CompatibilityField
    status: FindingStatus
    line_item_ids: list[str] = Field(default_factory=list)
    explanation: str
    evidence_references: list[str] = Field(default_factory=list)


class LineCountValidation(StrictModel):
    actual_count: int = Field(ge=0)
    minimum_count: int = Field(ge=1)
    maximum_count: int = Field(ge=1)
    status: FindingStatus
    explanation: str


class AppliedRuleReference(StrictModel):
    rule_id: str
    rule_version: str
    source_reference: str
    source_pinpoint: str | None = None


class ProposedBatchGroup(StrictModel):
    group_id: str
    included_line_item_ids: list[str]
    rule_reference: AppliedRuleReference
    grouping_rationale: str
    compatibility_results: list[CompatibilityResult] = Field(default_factory=list)
    line_count_validation: LineCountValidation
    warnings: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    human_review_required: bool


class UnassignedLineItem(StrictModel):
    line_item_id: str
    status: FindingStatus
    reason_code: str
    explanation: str
    related_line_item_ids: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)


class DuplicateFinding(StrictModel):
    duplicate_type: Literal["CONFIRMED", "POTENTIAL", "SOURCE_REFERENCE_REUSED", "CONFLICTING_REPRESENTATION"]
    line_item_ids: list[str]
    source_references: list[str] = Field(default_factory=list)
    explanation: str
    human_review_required: bool


class ConflictFinding(StrictModel):
    code: str
    line_item_ids: list[str]
    field: CompatibilityField | None = None
    explanation: str
    evidence_references: list[str] = Field(default_factory=list)


class IncompatibilityFinding(StrictModel):
    rule_id: str
    line_item_ids: list[str]
    field: CompatibilityField
    explanation: str
    evidence_references: list[str] = Field(default_factory=list)


class BatchAssessmentResponse(StrictModel):
    configuration_governance: dict[str, Any] | None = None
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    overall_status: AssessmentStatus
    proposed_groups: list[ProposedBatchGroup] = Field(default_factory=list)
    unassigned_line_items: list[UnassignedLineItem] = Field(default_factory=list)
    duplicate_findings: list[DuplicateFinding] = Field(default_factory=list)
    conflict_findings: list[ConflictFinding] = Field(default_factory=list)
    incompatibility_findings: list[IncompatibilityFinding] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    applied_rules: list[AppliedRuleReference] = Field(default_factory=list)
    human_review_required: bool
    human_review_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    ruleset_version: str
    software_version: str
    assessment_timestamp: datetime
    is_legal_determination: Literal[False] = False
    is_submission_authorization: Literal[False] = False
    validation_errors: list[str] = Field(default_factory=list)

    @field_validator("assessment_timestamp")
    @classmethod
    def response_timestamp_must_be_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment_timestamp must include a timezone offset")
        return value
