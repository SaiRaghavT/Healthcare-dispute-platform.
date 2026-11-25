"""Immutable deadline policies and calendar records; no legal periods or evidence."""
from datetime import date, datetime
from hashlib import sha256
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AnyHttpUrl, Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from ..py07_eligibility_pathway.governance_schemas import (
    ArchivedSourceEvidence, FrozenGovernanceModel, GovernanceState,
    restore_snapshot, snapshot_digest, snapshot_json,
)
from .schemas import CalculationMode, DeadlineAssessmentRequest, DeadlineAssessmentResponse, DeadlineRule, EventType


def aware(value):
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise ValueError("governance times must be timezone-aware")
    return value


def zone(value):
    try:
        ZoneInfo(value)
    except (ValueError, KeyError):
        raise ValueError("an explicit valid IANA timezone is required") from None
    return value


class SourceReference(FrozenGovernanceModel):
    source_url: AnyHttpUrl
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pinpoint: StrictStr = Field(min_length=1)
    publication_date: date

    @field_validator("source_url")
    @classmethod
    def trusted_url_shape(cls, value):
        if value.scheme != "https" or value.username is not None or value.password is not None:
            raise ValueError("sources require HTTPS without embedded credentials")
        return value


class ApprovalMetadata(FrozenGovernanceModel):
    version: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    state: GovernanceState = GovernanceState.DRAFT
    owner_reference: StrictStr = Field(min_length=1)
    approver_reference: StrictStr | None = Field(default=None, min_length=1)
    approval_reference: StrictStr | None = Field(default=None, min_length=1)
    approved_at: datetime | None = None
    review_due_at: datetime | None = None

    @field_validator("approved_at", "review_due_at")
    @classmethod
    def aware_times(cls, value):
        return aware(value)

    @model_validator(mode="after")
    def approval_record(self):
        if self.state == GovernanceState.APPROVED and not all((self.approver_reference,
                self.approval_reference, self.approved_at, self.review_due_at)):
            raise ValueError("approved records require explicit approval identity, evidence, time and review deadline")
        if self.approved_at and self.review_due_at and self.review_due_at <= self.approved_at:
            raise ValueError("review must expire after approval")
        return self

    @property
    def digest(self):
        return snapshot_digest(self)


class ScopeConstraint(FrozenGovernanceModel):
    field: StrictStr = Field(pattern=r"^(plan_context|jurisdiction_context)\.[A-Za-z][A-Za-z0-9_]*$")
    accepted_values: tuple[StrictStr, ...] = Field(min_length=1)

    @field_validator("accepted_values")
    @classmethod
    def nonblank(cls, values):
        if any(not value.strip() or value != value.strip() for value in values):
            raise ValueError("scope values must be explicit nonblank strings")
        return values


class DeadlineScope(FrozenGovernanceModel):
    description: StrictStr = Field(min_length=1)
    universal: StrictBool = False
    constraints: tuple[ScopeConstraint, ...] = ()

    @model_validator(mode="after")
    def explicit_scope(self):
        if self.universal == bool(self.constraints):
            raise ValueError("declare universal scope or explicit constraints")
        if len({item.field for item in self.constraints}) != len(self.constraints):
            raise ValueError("scope fields must be unique")
        return self


class DeadlineRuleSnapshot(FrozenGovernanceModel):
    rule_payload: str
    source: SourceReference
    calendar_id: StrictStr | None = Field(default=None, min_length=1)
    calendar_version: StrictStr | None = Field(default=None, min_length=1)

    @property
    def rule(self):
        return DeadlineRule.model_validate(restore_snapshot(self.rule_payload))

    @model_validator(mode="after")
    def aligned_rule(self):
        rule = self.rule
        if snapshot_json(rule) != self.rule_payload:
            raise ValueError("rule snapshots must be canonical validated records")
        if rule.source_reference != str(self.source.source_url) or rule.source_pinpoint != self.source.pinpoint:
            raise ValueError("rule and reviewed source references disagree")
        if rule.effective_from is None or rule.effective_date_basis is None:
            raise ValueError("governed rules require an explicit effective interval and event basis")
        if rule.calculation_mode == CalculationMode.BUSINESS_DAYS:
            if not self.calendar_id or not self.calendar_version or rule.holiday_calendar_reference != self.calendar_id:
                raise ValueError("business rules require an exact versioned calendar binding")
        elif self.calendar_id is not None or self.calendar_version is not None:
            raise ValueError("calendar-day rules do not use a business calendar")
        return self


class DeadlineRuleBundle(ApprovalMetadata):
    bundle_id: StrictStr = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    jurisdiction: StrictStr = Field(pattern=r"^(\*|[A-Z]{2})$")
    scope: DeadlineScope
    applicability_event: EventType
    effective_from: date
    effective_to: date | None = None
    governing_timezone: StrictStr
    rules: tuple[DeadlineRuleSnapshot, ...] = Field(min_length=1)

    _zone = field_validator("governing_timezone")(zone)

    @model_validator(mode="after")
    def coherent_bundle(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("invalid bundle effective interval")
        ids = [item.rule.rule_id for item in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("a bundle cannot contain multiple definitions or versions of a rule")
        if self.state == GovernanceState.APPROVED:
            for item in self.rules:
                rule = item.rule
                if rule.approval_status != "approved" or not rule.enabled:
                    raise ValueError("approved bundles require enabled approved rule bodies")
                if not rule.fixture_only and (rule.owner != self.owner_reference or rule.approver != self.approver_reference):
                    raise ValueError("rule approval identities must align with the bundle")
                if self.approved_at.date() < item.source.publication_date:
                    raise ValueError("approval cannot precede source publication")
        return self


class RegistryEvent(FrozenGovernanceModel):
    subject: StrictStr = Field(min_length=1)
    recorded_at: datetime
    previous_registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    before_snapshot: str | None = None
    after_snapshot: str

    _aware = field_validator("recorded_at")(aware)

    @model_validator(mode="after")
    def coherent_history(self):
        after = DeadlineRuleBundle.model_validate(restore_snapshot(self.after_snapshot))
        if snapshot_json(after) != self.after_snapshot:
            raise ValueError("history requires canonical bundle snapshots")
        if self.before_snapshot is not None:
            before = DeadlineRuleBundle.model_validate(restore_snapshot(self.before_snapshot))
            if snapshot_json(before) != self.before_snapshot or (before.bundle_id, before.version) != (after.bundle_id, after.version):
                raise ValueError("transition history identities disagree")
        return self


class DeadlineRuleRegistry(FrozenGovernanceModel):
    version: StrictStr = Field(default="py08-empty-governance-v1", min_length=1)
    bundles: tuple[DeadlineRuleBundle, ...] = ()
    history: tuple[RegistryEvent, ...] = ()

    @property
    def digest(self):
        return snapshot_digest(self)

    @model_validator(mode="after")
    def unique_versions(self):
        if len({(b.bundle_id, b.version) for b in self.bundles}) != len(self.bundles):
            raise ValueError("duplicate bundle versions")
        definitions = {}
        for bundle in self.bundles:
            for item in bundle.rules:
                key = (item.rule.rule_id, item.rule.rule_version)
                # Approval state can change, but timing criteria cannot change under a version.
                body = item.rule.model_dump(exclude={"approval_status", "approver", "enabled"})
                value = snapshot_digest((body, item.source, item.calendar_id, item.calendar_version))
                if key in definitions and definitions[key] != value:
                    raise ValueError("inconsistent definitions of one deadline rule version")
                definitions[key] = value
        return self


class CalendarDefinition(ApprovalMetadata):
    calendar_id: StrictStr = Field(min_length=1)
    timezone_name: StrictStr
    jurisdiction: StrictStr = Field(pattern=r"^(\*|[A-Z]{2})$")
    coverage_start: date
    coverage_end: date
    weekends: tuple[StrictInt, ...]
    holidays: tuple[date, ...]
    complete: StrictBool = False
    provenance: tuple[SourceReference, ...] = Field(min_length=1)

    _zone = field_validator("timezone_name")(zone)

    @model_validator(mode="after")
    def reliable_shape(self):
        if self.coverage_end < self.coverage_start:
            raise ValueError("invalid calendar coverage")
        if any(type(day) is not int or not 0 <= day <= 6 for day in self.weekends) or len(set(self.weekends)) == 7:
            raise ValueError("calendar must have valid working weekdays")
        if len(set(self.weekends)) != len(self.weekends) or len(set(self.holidays)) != len(self.holidays):
            raise ValueError("duplicate calendar dates or weekdays")
        if any(not self.coverage_start <= day <= self.coverage_end for day in self.holidays):
            raise ValueError("holidays outside declared coverage")
        if self.state == GovernanceState.APPROVED and any(self.approved_at.date() < p.publication_date for p in self.provenance):
            raise ValueError("calendar approval precedes provenance publication")
        return self


class CalendarRegistry(FrozenGovernanceModel):
    version: StrictStr = Field(default="py08-empty-calendars-v1", min_length=1)
    calendars: tuple[CalendarDefinition, ...] = ()

    @model_validator(mode="after")
    def unique_versions(self):
        if len({(c.calendar_id, c.version) for c in self.calendars}) != len(self.calendars):
            raise ValueError("duplicate calendar ID/version")
        return self


class DeadlineGovernanceFinding(FrozenGovernanceModel):
    code: str
    reference: str | None = None
    explanation: str


class DeadlineEvaluationSnapshot(FrozenGovernanceModel):
    selection_status: Literal["SELECTED", "UNKNOWN", "CONFLICT"]
    evaluation_at: datetime
    governing_timezone: str | None = None
    input_snapshot: str
    input_digest: str
    normalized_input_snapshot: str | None = None
    normalized_input_digest: str | None = None
    registry_snapshot: str
    registry_digest: str
    calendar_registry_snapshot: str
    calendar_registry_digest: str
    policy_snapshot: str
    policy_digest: str
    selected_bundle_snapshot: str | None = None
    selected_bundle_digest: str | None = None
    calendar_snapshots: tuple[str, ...] = ()
    calendar_digests: tuple[str, ...] = ()
    result_snapshot: str
    result_digest: str
    findings: tuple[DeadlineGovernanceFinding, ...] = ()

    _aware = field_validator("evaluation_at")(aware)

    @model_validator(mode="after")
    def integrity(self):
        if len(self.calendar_snapshots) != len(self.calendar_digests):
            raise ValueError("calendar snapshots and digests disagree")
        pairs = [(getattr(self, f"{key}_snapshot"), getattr(self, f"{key}_digest")) for key in
                 ("input", "normalized_input", "registry", "calendar_registry", "policy", "selected_bundle", "result")]
        for payload, digest in [*pairs, *zip(self.calendar_snapshots, self.calendar_digests)]:
            if payload is None:
                if digest is not None:
                    raise ValueError("digest without snapshot")
            elif sha256(payload.encode()).hexdigest() != digest or snapshot_json(restore_snapshot(payload)) != payload:
                raise ValueError("snapshot integrity check failed")
        request = DeadlineAssessmentRequest.model_validate(restore_snapshot(self.input_snapshot))
        result = DeadlineAssessmentResponse.model_validate(restore_snapshot(self.result_snapshot))
        if (request.dispute_id, request.assessment_id, request.correlation_id) != (result.dispute_id, result.assessment_id, result.correlation_id):
            raise ValueError("snapshot identities disagree")
        registry = DeadlineRuleRegistry.model_validate(restore_snapshot(self.registry_snapshot))
        calendars = CalendarRegistry.model_validate(restore_snapshot(self.calendar_registry_snapshot))
        if self.normalized_input_snapshot is not None:
            normalized = DeadlineAssessmentRequest.model_validate(restore_snapshot(self.normalized_input_snapshot))
            if (request.dispute_id, request.assessment_id, request.correlation_id) != (
                    normalized.dispute_id, normalized.assessment_id, normalized.correlation_id):
                raise ValueError("normalized input identities disagree")
        if self.selected_bundle_snapshot is not None:
            bundle = DeadlineRuleBundle.model_validate(restore_snapshot(self.selected_bundle_snapshot))
            if bundle.digest not in {b.digest for b in registry.bundles} or self.governing_timezone != bundle.governing_timezone:
                raise ValueError("selected bundle does not match the recorded registry/timezone")
        if self.selection_status == "SELECTED" and (self.selected_bundle_snapshot is None or self.normalized_input_snapshot is None):
            raise ValueError("selected evaluations require approved inputs and bundle snapshots")
        if self.selection_status == "SELECTED":
            policy = restore_snapshot(self.policy_snapshot)
            if bundle.state != GovernanceState.APPROVED or bundle.digest not in policy["released_bundle_digests"]:
                raise ValueError("selected bundle lacks its recorded release binding")
            expected_time = self.evaluation_at.astimezone(ZoneInfo(bundle.governing_timezone))
            if normalized.assessment_timestamp != expected_time or result.assessment_timestamp != expected_time:
                raise ValueError("governed monitoring must use the trusted evaluation instant")
            if result.ruleset_version != f"{bundle.bundle_id}@{bundle.version}":
                raise ValueError("result does not match selected ruleset")
        for payload in self.calendar_snapshots:
            calendar = CalendarDefinition.model_validate(restore_snapshot(payload))
            if calendar.digest not in {c.digest for c in calendars.calendars}:
                raise ValueError("selected calendar not in recorded registry")
            if self.selection_status == "SELECTED" and (
                    calendar.state != GovernanceState.APPROVED or calendar.digest not in policy["released_calendar_digests"]):
                raise ValueError("selected calendar lacks its recorded release binding")
        if self.selection_status == "SELECTED":
            bindings = {(CalendarDefinition.model_validate(restore_snapshot(p)).calendar_id,
                         CalendarDefinition.model_validate(restore_snapshot(p)).version) for p in self.calendar_snapshots}
            if any((item.calendar_id, item.calendar_version) not in bindings for item in bundle.rules
                   if item.rule.calculation_mode == CalculationMode.BUSINESS_DAYS):
                raise ValueError("selected evaluation is missing a bound calendar")
        return self


class GovernedDeadlineResult(FrozenGovernanceModel):
    audit: DeadlineEvaluationSnapshot
    is_legal_determination: Literal[False] = False

    @property
    def assessment(self):
        # A fresh mutable legacy response never mutates the immutable audit.
        return DeadlineAssessmentResponse.model_validate(restore_snapshot(self.audit.result_snapshot))

    @property
    def human_review_required(self):
        return self.assessment.human_review_required
