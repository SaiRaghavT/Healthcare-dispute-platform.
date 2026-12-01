"""Public, provenance-aware PY-07 request and response contracts.

These schemas define a configurable screening mechanism, not approved legal criteria.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AssessmentStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class FactAvailability(StrEnum):
    AVAILABLE = "available"
    MISSING = "missing"
    CONFLICT = "conflict"


class RuleApprovalStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REVOKED = "revoked"


class RuleResultStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    CONFLICT = "CONFLICT"


class ConditionOperator(StrEnum):
    EQ = "eq"
    NE = "ne"
    IN = "in"
    NOT_IN = "not_in"
    EXISTS = "exists"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FactValue(StrictModel):
    """A fact with explicit availability and provenance; unknown is not false."""

    value: Any = None
    availability: FactAvailability = FactAvailability.MISSING
    source: str | None = None
    observed_at: datetime | None = None
    effective_date: date | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    reason: str | None = None

    @model_validator(mode="after")
    def validate_availability(self) -> FactValue:
        if self.availability == FactAvailability.AVAILABLE and self.value is None:
            raise ValueError("available facts must contain a value")
        if self.availability != FactAvailability.AVAILABLE and self.value is not None:
            raise ValueError("missing/conflicting facts must not contain a single value")
        self.evidence_refs = list(dict.fromkeys(ref.strip() for ref in self.evidence_refs if ref.strip()))
        return self


class FactConflict(StrictModel):
    fact_path: str = Field(min_length=1)
    values: list[Any] = Field(min_length=2)
    evidence_refs: list[str] = Field(default_factory=list)
    explanation: str = ""


class EvidenceReference(StrictModel):
    evidence_id: str = Field(min_length=1)
    evidence_type: str | None = None
    source: str | None = None
    content_hash: str | None = None
    created_at: datetime | None = None
    received_at: datetime | None = None
    effective_date: date | None = None
    verification_status: Literal["unverified", "verified", "rejected", "unavailable"] = "unverified"


class DisputeContext(StrictModel):
    """Grouped fact maps; facts are intentionally not inferred or defaulted."""

    service: dict[str, FactValue] = Field(default_factory=dict)
    negotiation: dict[str, FactValue] = Field(default_factory=dict)
    provider: dict[str, FactValue] = Field(default_factory=dict)
    payer: dict[str, FactValue] = Field(default_factory=dict)
    plan: dict[str, FactValue] = Field(default_factory=dict)
    jurisdiction: dict[str, FactValue] = Field(default_factory=dict)
    other: dict[str, FactValue] = Field(default_factory=dict)
    conflicts: list[FactConflict] = Field(default_factory=list)

    def fact(self, fact_path: str) -> FactValue | None:
        group, separator, name = fact_path.partition(".")
        if not separator:
            return self.other.get(group)
        return getattr(self, group, {}).get(name) if group in {
            "service", "negotiation", "provider", "payer", "plan", "jurisdiction", "other"
        } else None


class EligibilityAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID = Field(default_factory=uuid4)
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    context: DisputeContext = Field(default_factory=DisputeContext)
    evidence_references: list[str] = Field(default_factory=list)
    qpa_validation_context: dict[str, Any] | None = None
    requested_ruleset_version: str | None = None


class RuleCondition(StrictModel):
    fact_path: str = Field(min_length=1)
    operator: ConditionOperator
    expected_value: Any = None


class RuleEvaluationConfiguration(StrictModel):
    """All conditions must hold; no arbitrary code/expression evaluation is allowed."""

    conditions: list[RuleCondition] = Field(min_length=1)
    human_review_required: bool = True


class RuleDefinition(StrictModel):
    rule_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    enabled: bool = False
    approval_status: RuleApprovalStatus = RuleApprovalStatus.DRAFT
    rule_version: str = Field(min_length=1)
    source_reference: str = Field(min_length=1)
    jurisdiction: str | None = None
    applicable_date_basis: str = "service.service_date"
    effective_from: date | None = None
    effective_to: date | None = None
    required_facts: list[str] = Field(default_factory=list)
    evaluation: RuleEvaluationConfiguration
    owner: str | None = None
    approver: str | None = None
    fixture_only: bool = False

    @model_validator(mode="after")
    def validate_rule_governance(self) -> RuleDefinition:
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if (
            self.approval_status == RuleApprovalStatus.APPROVED
            and not self.fixture_only
            and (not self.owner or not self.approver)
        ):
            raise ValueError("approved production rules require owner and approver metadata")
        if self.enabled and self.approval_status != RuleApprovalStatus.APPROVED:
            # Invalid governance state is rejected rather than silently made executable.
            self.enabled = False
        return self


class RuleEvaluationResult(StrictModel):
    rule_id: str
    rule_version: str
    source_reference: str
    status: RuleResultStatus
    explanation: str
    fact_paths: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    conflicting_information: list[str] = Field(default_factory=list)
    human_review_required: bool = True


class EligibilityFinding(StrictModel):
    code: str
    status: AssessmentStatus
    explanation: str
    rule_id: str | None = None
    evidence_references: list[str] = Field(default_factory=list)


class EligibilityAssessmentResponse(StrictModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID
    correlation_id: str = Field(min_length=1)
    assessment_status: AssessmentStatus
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
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    is_legal_determination: Literal[False] = False
    validation_errors: list[str] = Field(default_factory=list)


class PY07Config(StrictModel):
    ruleset_version: str = "py07-empty-production-v1"
    rules: list[RuleDefinition] = Field(default_factory=list)
    allow_test_fixtures: bool = False
