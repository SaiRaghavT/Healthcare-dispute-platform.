"""Validated PY-13 contracts and typed adapters for existing payer-agent outputs."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
import math
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...qpa_schemas import QPAValidationOutput
from ..py07_eligibility_pathway.schemas import EligibilityAssessmentResponse
from ..py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from ..py11_batching.schemas import BatchAssessmentResponse
from ..py12_financial_exposure.schemas import FinancialAssessmentResponse


# Computational safeguards only; not approved triage or business thresholds.
MAX_REQUEST_BYTES = 1_000_000
MAX_REQUEST_NODES = 100_000
MAX_REQUEST_DEPTH = 50
MAX_RULES = 100


def bounded_request(data):
    """Check size/depth before serializing mutable nested models or containers."""
    pending, nodes, size = [(data, 0)], 0, 0
    while pending:
        value, depth = pending.pop()
        nodes += 1
        if nodes > MAX_REQUEST_NODES or depth > MAX_REQUEST_DEPTH:
            raise ValueError('request_structure_limit_exceeded')
        if isinstance(value, BaseModel):
            pending.append((dict(value), depth + 1))
        elif isinstance(value, dict):
            if len(value) * 2 + len(pending) > MAX_REQUEST_NODES:
                raise ValueError('request_structure_limit_exceeded')
            if any(not isinstance(key, str) for key in value):
                raise ValueError('request_keys_must_be_strings')
            pending.extend((item, depth + 1) for pair in value.items() for item in pair)
            size += len(value) * 4
        elif isinstance(value, (list, tuple)):
            if len(value) + len(pending) > MAX_REQUEST_NODES:
                raise ValueError('request_structure_limit_exceeded')
            pending.extend((item, depth + 1) for item in value)
            size += len(value) * 2
        elif isinstance(value, str):
            if len(value) > MAX_REQUEST_BYTES:
                raise ValueError('request_size_limit_exceeded')
            size += len(value.encode('utf-8')) + 2
        elif value is None or isinstance(value, (bool, int, float, Decimal, date, UUID)):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError('request_value_must_be_finite')
            size += len(str(value)) + 2
        else:
            raise ValueError('unsupported_request_value_type')
        if size > MAX_REQUEST_BYTES:
            raise ValueError('request_size_limit_exceeded')
    return data


def revalidate(model, value):
    """Reconstruct every nested model, including models embedded in dictionaries."""
    bounded_request(value)

    def plain(item):
        if isinstance(item, BaseModel):
            item = dict(item)
        if isinstance(item, dict):
            return {key: plain(val) for key, val in item.items()}
        if isinstance(item, (list, tuple)):
            return [plain(val) for val in item]
        return item

    return model.model_validate(plain(value))


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PriorityLevel(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class Dimension(StrEnum):
    DEADLINE_URGENCY = "deadline_urgency"
    FINANCIAL_EXPOSURE = "financial_exposure"
    ELIGIBILITY_PATHWAY = "eligibility_pathway_risk"
    QPA_VALIDATION = "qpa_validation_risk"
    EVIDENCE_COMPLETENESS = "evidence_completeness"
    BATCHING_ISSUES = "batching_grouping_issues"
    OPERATIONAL_RISK = "operational_risk"
    DISPUTE_AGE = "dispute_age_workflow_delay"
    DATA_UNCERTAINTY = "data_uncertainty_conflicts"


class EvidenceContext(StrictModel):
    required_count: int | None = Field(default=None, ge=0)
    available_count: int | None = Field(default=None, ge=0)
    missing_references: list[str] = Field(default_factory=list)
    verification_status: str | None = None
    conflict_indicators: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def count_consistency(self):
        if self.required_count is not None and self.available_count is not None and self.available_count > self.required_count:
            raise ValueError("available_count cannot exceed required_count")
        return self


class OperationalContext(StrictModel):
    workflow_status: str | None = None
    pending_tasks: list[str] = Field(default_factory=list)
    escalation_indicators: list[str] = Field(default_factory=list)
    previous_review_findings: list[str] = Field(default_factory=list)
    manual_review_required: bool = False


class TriageAssessmentRequest(StrictModel):
    dispute_id: str = Field(min_length=1)
    assessment_id: UUID = Field(default_factory=uuid4)
    correlation_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    assessment_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    claim_id: str | None = None
    claim_number: str | None = None
    provider_id: str | None = None
    tenant_reference: str | None = None
    payer_entity_reference: str | None = None
    dispute_created_at: datetime | None = None
    dispute_status: str | None = None
    py12_financial_context: FinancialAssessmentResponse | None = None
    py08_deadline_context: DeadlineAssessmentResponse | None = None
    py07_eligibility_context: EligibilityAssessmentResponse | None = None
    py05_qpa_context: QPAValidationOutput | None = None
    py11_batching_context: BatchAssessmentResponse | None = None
    evidence: EvidenceContext | None = None
    operational: OperationalContext = Field(default_factory=OperationalContext)
    data_conflicts: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def enforce_request_bounds(cls, data):
        return bounded_request(data)

    @field_validator("assessment_timestamp")
    @classmethod
    def timestamp_aware(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("assessment_timestamp must include a timezone offset")
        return value

    @field_validator("dispute_created_at")
    @classmethod
    def created_aware(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("dispute_created_at must include a timezone offset")
        return value

    @model_validator(mode="after")
    def validate_context_ids(self):
        for name in ("py12_financial_context", "py08_deadline_context", "py07_eligibility_context", "py11_batching_context"):
            context = getattr(self, name)
            if context is not None and context.dispute_id != self.dispute_id:
                raise ValueError(f"{name}.dispute_id must match dispute_id")
        if self.py05_qpa_context is not None and self.claim_number and self.py05_qpa_context.claim_number != self.claim_number:
            raise ValueError("py05_qpa_context.claim_number must match claim_number")
        if (self.dispute_created_at and self.dispute_created_at.astimezone(timezone.utc)
                > self.assessment_timestamp.astimezone(timezone.utc)):
            raise ValueError("dispute_created_at cannot be after assessment_timestamp")
        return self


    @field_validator("source_references")
    @classmethod
    def normalize_source_references(cls, values):
        return list(dict.fromkeys(value.strip() for value in values if value.strip()))


class TriageRule(StrictModel):
    rule_id: str = Field(min_length=1)
    rule_version: str = Field(min_length=1)
    name: str = Field(min_length=1)
    approval_status: str = "draft"
    enabled: bool = False
    fixture_only: bool = False
    source_reference: str = Field(min_length=1)
    source_pinpoint: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    owner: str | None = None
    approver: str | None = None
    # Score lookup tables and their category boundaries are approved as one policy artifact.
    weights: dict[Dimension, Decimal]
    category_scores: dict[Dimension, dict[str, int]]
    priority_thresholds: dict[PriorityLevel, int]
    financial_currency: str | None = None
    financial_amount_basis: Literal["remaining_disputed_amount", "baseline_exposure"] | None = None
    financial_medium_threshold: Decimal | None = None
    financial_high_threshold: Decimal | None = None
    age_medium_days: int | None = Field(default=None, ge=0)
    age_high_days: int | None = Field(default=None, ge=0)
    escalation_categories: dict[Dimension, list[str]] = Field(default_factory=dict)
    critical_evidence_gap_escalation: bool = False

    @field_validator("financial_medium_threshold", "financial_high_threshold")
    @classmethod
    def finite_nonnegative_threshold(cls, value):
        if value is not None and (not value.is_finite() or value < 0):
            raise ValueError("financial thresholds must be finite and nonnegative")
        return value

    @field_validator("financial_currency")
    @classmethod
    def normalize_financial_currency(cls, value):
        if value is None:
            return None
        value = value.strip().upper()
        if len(value) != 3 or not value.isalpha():
            raise ValueError("financial_currency must be a three-letter code")
        return value

    @model_validator(mode="after")
    def validate_governance_and_policy(self):
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        if self.approval_status == "approved" and not self.fixture_only:
            if not self.owner or not self.approver or not self.effective_from or not self.source_pinpoint:
                raise ValueError("approved production triage rules require owner, approver, effective_from and source_pinpoint")
        if any(not value.is_finite() or value < 0 for value in self.weights.values()):
            raise ValueError("weights must be finite nonnegative Decimal values")
        if self.weights and sum(self.weights.values(), Decimal(0)) <= 0:
            raise ValueError("at least one configured weight must be positive")
        if any(score < 0 or score > 100 for mapping in self.category_scores.values() for score in mapping.values()):
            raise ValueError("category scores must be between 0 and 100")
        if set(self.priority_thresholds) != set(PriorityLevel):
            raise ValueError("priority_thresholds must define all four priority levels")
        if any(value < 0 or value > 100 for value in self.priority_thresholds.values()):
            raise ValueError("priority thresholds must be between 0 and 100")
        if not (self.priority_thresholds[PriorityLevel.CRITICAL] >= self.priority_thresholds[PriorityLevel.HIGH]
                >= self.priority_thresholds[PriorityLevel.MEDIUM] >= self.priority_thresholds[PriorityLevel.LOW]):
            raise ValueError("priority thresholds must descend from CRITICAL through LOW")
        if self.financial_medium_threshold is not None and self.financial_medium_threshold < 0:
            raise ValueError("financial thresholds must be nonnegative")
        if self.financial_high_threshold is not None and self.financial_high_threshold < 0:
            raise ValueError("financial thresholds must be nonnegative")
        if self.financial_medium_threshold is not None and self.financial_high_threshold is not None and self.financial_high_threshold < self.financial_medium_threshold:
            raise ValueError("financial_high_threshold must be >= financial_medium_threshold")
        if self.financial_medium_threshold is not None or self.financial_high_threshold is not None:
            if not self.financial_currency or not self.financial_amount_basis:
                raise ValueError("financial_currency and financial_amount_basis are required when financial thresholds are configured")
        if self.age_medium_days is not None and self.age_high_days is not None and self.age_high_days < self.age_medium_days:
            raise ValueError("age_high_days must be >= age_medium_days")
        return self


class PY13Config(StrictModel):
    configuration_name: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str | None = None
    approving_authority: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None
    ruleset_version: str = "py13-empty-production-v1"
    rules: list[TriageRule] = Field(default_factory=list, max_length=MAX_RULES)
    allow_test_fixtures: bool = False
    software_version: str = "py13-phase1"

    @model_validator(mode="before")
    @classmethod
    def enforce_config_bounds(cls, data):
        return bounded_request(data)

    @model_validator(mode="after")
    def unique_rule_ids(self):
        ids = [rule.rule_id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("triage rule IDs must be unique")
        return self


class DimensionAssessment(StrictModel):
    dimension: Dimension
    category: str
    score: int | None
    weight: Decimal | None
    contribution: Decimal | None
    explanation: str
    source_references: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class RecommendedAction(StrictModel):
    action_code: str
    description: str
    reason: str
    source_references: list[str] = Field(default_factory=list)


class TriageAssessmentResponse(StrictModel):
    configuration_governance: dict[str, Any] | None = None
    dispute_id: str
    assessment_id: UUID
    correlation_id: str
    assessment_timestamp: datetime
    priority: PriorityLevel | None
    priority_status: str
    overall_score: Decimal | None
    dimensions: list[DimensionAssessment]
    escalation_required: bool
    escalation_reasons: list[str]
    human_review_required: bool
    human_review_reasons: list[str]
    recommended_actions: list[RecommendedAction]
    selected_rule_id: str | None
    selected_rule_version: str | None
    ruleset_version: str
    software_version: str
    missing_information: list[str]
    source_references: list[str] = Field(default_factory=list)
    warnings: list[str]
    is_legal_determination: bool = False
    is_financial_decision: bool = False
    is_settlement_authorization: bool = False
    validation_errors: list[str] = Field(default_factory=list)
