"""Additive protected API contracts; existing calculation contracts are unchanged."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from .agents.py08_deadline_compliance.schemas import StrictModel, DeadlineAssessmentResponse, DeadlineResult
from .agents.py08_deadline_compliance.lifecycle_schemas import DeadlineEventScope, DeadlineLifecycleAssessment, DeadlineLifecycleResult, CalendarVersionReference


class AssessDeadlineBody(StrictModel):
    claim_id: UUID
    line_id: UUID | None = None
    negotiation_cycle_id: str = Field(min_length=1, max_length=128)
    correlation_id: str | None = Field(default=None, min_length=1, max_length=128)
    expected_head_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class DeadlineAssessmentView(StrictModel):
    assessment_id: UUID
    dispute_id: UUID
    scope: DeadlineEventScope
    revision: int = Field(ge=1)
    created_at: datetime
    governing_timezone: str | None
    preparation_status: Literal["READY", "UNKNOWN", "CONFLICT"]
    assessment: DeadlineAssessmentResponse
    lifecycle: DeadlineLifecycleAssessment
    governance_digest: str
    preparation_digest: str
    digest: str

    @model_validator(mode="after")
    def consistent_snapshot(self):
        if self.digest != snapshot_digest(self.model_dump(mode="python", exclude={"digest"})):
            raise ValueError("assessment snapshot digest mismatch")
        if (str(self.dispute_id) != self.assessment.dispute_id or self.assessment_id != self.assessment.assessment_id
                or self.scope.dispute_id != self.dispute_id or self.lifecycle.assessment_id != self.assessment_id
                or self.lifecycle.claim_id != self.scope.claim_id or self.lifecycle.line_id != self.scope.line_id
                or self.lifecycle.negotiation_cycle_id != self.scope.negotiation_cycle_id
                or self.lifecycle.dispute_id != str(self.dispute_id)
                or self.lifecycle.correlation_id != self.assessment.correlation_id):
            raise ValueError("assessment snapshot scope mismatch")
        return self


class StoredDeadlineResult(StrictModel):
    calculation: DeadlineResult
    lifecycle: DeadlineLifecycleResult | None = None
    calendar_versions: list[CalendarVersionReference] = Field(default_factory=list)


MonitorStatus = Literal["UPCOMING", "DUE", "OVERDUE", "COMPLETED", "UNKNOWN", "CONFLICT"]


class DeadlineMonitorItem(StrictModel):
    result_id: UUID
    assessment_id: UUID
    scope: DeadlineEventScope
    status: MonitorStatus
    rule_id: str | None
    rule_version: str | None
    ruleset_version: str
    calendar_versions: list[CalendarVersionReference]
    governance_digest: str
    assessment_digest: str
    milestone_id: str | None
    lifecycle_status: str
    due_date: date | None
    completed_date: date | None
    days_remaining: int | None
    days_overdue: int | None
    governing_timezone: str | None
    source_snapshot_at: datetime
    evaluated_at: datetime
    requires_refresh: bool
    human_review_required: bool
    evidence_references: list[str]
    source_references: list[str]
