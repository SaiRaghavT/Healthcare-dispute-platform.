"""Strict contracts for deterministic PY-16 readiness assessment."""
from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...qpa_schemas import QPAValidationOutput
from ..py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from ..py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from ..py11_batching.schemas import BatchAssessmentResponse
from ..py12_financial_exposure.schemas import FinancialAssessmentResponse
from ..py13_dispute_triage.schemas import TriageAssessmentResponse
from ..py15_negotiation_strategy.schemas import NegotiationAssessmentResponse


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReadinessStatus(StrEnum):
    READY_FOR_NEXT_STAGE = "READY_FOR_NEXT_STAGE"
    READY_FOR_HUMAN_REVIEW = "READY_FOR_HUMAN_REVIEW"
    NOT_READY = "NOT_READY"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class DimensionStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"


class Dimension(StrEnum):
    QPA = "qpa"
    ELIGIBILITY = "eligibility"
    DEADLINE = "deadline"
    BATCHING = "batching"
    FINANCIAL = "financial"
    TRIAGE = "triage"
    NEGOTIATION = "negotiation"
    EVIDENCE = "evidence"
    APPROVAL = "approval"


class FindingSeverity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class EvidenceStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    CONFLICT = "CONFLICT"


class ApprovalStatus(StrEnum):
    APPROVED = "APPROVED"
    PENDING = "PENDING"
    MISSING = "MISSING"
    REJECTED = "REJECTED"


class EvidenceItem(StrictModel):
    evidence_type: str = Field(min_length=1)
    status: EvidenceStatus
    reference: str | None = None
    description: str | None = None
    source: str | None = None


class ApprovalRequirement(StrictModel):
    approval_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    required: bool = True
    status: ApprovalStatus = ApprovalStatus.MISSING
    approved_by: str | None = None
    approved_at: datetime | None = None
    reference: str | None = None

    @field_validator("approved_at")
    @classmethod
    def approval_timestamp_aware(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("approval timestamp must include a timezone offset")
        return value

    @model_validator(mode="after")
    def approval_metadata_consistent(self):
        if self.status == ApprovalStatus.APPROVED and (not self.approved_by or not self.approved_at):
            raise ValueError("approved requirement needs approver and timestamp")
        if self.status != ApprovalStatus.APPROVED and (self.approved_by is not None or self.approved_at is not None):
            raise ValueError("non-approved requirement cannot carry approval metadata")
        return self


class ReadinessRule(StrictModel):
    rule_id: str = Field(min_length=1)
    rule_version: str = Field(min_length=1)
    source_reference: str = Field(min_length=1)
    enabled: bool = False
    approval_status: Literal["draft", "pending_approval", "approved", "revoked"] = "draft"
    approved_by: str | None = None
    approved_at: datetime | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    fixture_only: bool = False
    required_dimensions: list[Dimension] = Field(default_factory=lambda: list(Dimension))
    critical_blocker_dimensions: list[Dimension] = Field(default_factory=list)
    required_evidence_types: list[str] = Field(default_factory=list)
    required_approval_ids: list[str] = Field(default_factory=list)

    @field_validator("approved_at")
    @classmethod
    def rule_approval_time_aware(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("rule approval timestamp must include a timezone offset")
        return value

    @model_validator(mode="after")
    def governance_consistent(self):
        # Stage 2 has no trusted applicability resolver. All existing checklist
        # dimensions remain mandatory; caller configuration cannot waive them.
        if set(self.required_dimensions) != set(Dimension):
            raise ValueError("all nine readiness dimensions are mandatory until trusted applicability is available")
        for name in ("required_dimensions", "critical_blocker_dimensions", "required_evidence_types", "required_approval_ids"):
            values = getattr(self, name)
            if len(set(values)) != len(values) or any(isinstance(v, str) and (not v.strip() or v != v.strip()) for v in values):
                raise ValueError(f"{name} must contain unique nonblank exact values")
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if self.approval_status == "approved" and not self.fixture_only and (not self.approved_by or not self.approved_at):
            raise ValueError("approved production readiness rule needs approver and timestamp")
        return self


class PY16Config(StrictModel):
    ruleset_version: str = "py16-empty-production-v1"
    software_version: str = "py16-1.0.0"
    rules: list[ReadinessRule] = Field(default_factory=list)
    allow_test_fixtures: bool = False
    configuration_name: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None

    @model_validator(mode="after")
    def unique_rule_ids(self):
        ids = [rule.rule_id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("readiness rule IDs must be unique")
        return self


class PY16Request(StrictModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID = Field(default_factory=uuid4)
    correlation_id: str = Field(default="py16", min_length=1)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    py05_qpa_result: QPAValidationOutput | None = None
    py07_eligibility_result: EligibilityAssessmentResponse | None = None
    py08_deadline_result: DeadlineAssessmentResponse | None = None
    py11_batching_result: BatchAssessmentResponse | None = None
    py12_financial_result: FinancialAssessmentResponse | None = None
    py13_triage_result: TriageAssessmentResponse | None = None
    py15_negotiation_result: NegotiationAssessmentResponse | None = None
    evidence: list[EvidenceItem] = Field(default_factory=list)
    approvals: list[ApprovalRequirement] = Field(default_factory=list)
    case_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("assessment_timestamp")
    @classmethod
    def timestamp_aware(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment_timestamp must include a timezone offset")
        return value

    @model_validator(mode="after")
    def approval_lifecycle(self):
        ids = [a.approval_id for a in self.approvals]
        if len(set(ids)) != len(ids):
            raise ValueError("approval IDs must be unique")
        if any(a.approved_at is not None and a.approved_at > self.assessment_timestamp for a in self.approvals):
            raise ValueError("approval cannot be issued after assessment_timestamp")
        return self


class ReadinessFinding(StrictModel):
    finding_id: str
    dimension: Dimension
    severity: FindingSeverity
    description: str
    source_agent: str
    source_status: str
    why_it_matters: str
    corrective_action: str
    human_review_required: bool = False
    source_references: list[str] = Field(default_factory=list)


class DimensionAssessment(StrictModel):
    dimension: Dimension
    status: DimensionStatus
    source_agent: str
    source_status: str
    explanation: str
    source_references: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    human_review_required: bool = False


class UpstreamAgentStatus(StrictModel):
    agent: str
    status: str
    present: bool
    assessment_id: str | None = None
    source_references: list[str] = Field(default_factory=list)


class CorrectiveAction(StrictModel):
    action_id: str
    priority: int
    description: str
    dimension: Dimension
    source_finding_id: str
    source_references: list[str] = Field(default_factory=list)
    requires_human_review: bool = False


class PY16Response(StrictModel):
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    assessment_timestamp: datetime
    overall_status: ReadinessStatus
    overall_explanation: str
    dimensions: list[DimensionAssessment]
    upstream_agent_statuses: list[UpstreamAgentStatus]
    findings: list[ReadinessFinding]
    blockers: list[str]
    missing_requirements: list[str]
    conflicts_and_exceptions: list[str]
    human_review_requirements: list[str]
    pending_approvals: list[str]
    recommended_corrective_actions: list[CorrectiveAction]
    ordered_action_plan: list[CorrectiveAction]
    evidence_completeness_summary: str
    source_agent_references: list[str]
    rule_id: str | None
    rule_version: str | None
    rule_approval_status: str | None
    audit_inputs: dict[str, Any]
    ruleset_version: str
    software_version: str
    is_legal_determination: bool = False
    is_submission_authorization: bool = False
    validation_errors: list[str] = Field(default_factory=list)
    configuration_governance: dict[str, Any] | None = None
