"""Trusted dependency-injected server providers for PY-13; HTTP never supplies rules, priority, or tier."""
from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from .agents.py12_financial_exposure.integration_schemas import (
    PY05FinancialContext,
    PY07FinancialContext,
    PY08FinancialContext,
    PY11FinancialContext,
)
from .agents.py13_dispute_triage.governance_schemas import (
    TriageHandlingInputs,
    TriageRuleRegistry,
    TrustedTriageGovernanceContext,
)
from .agents.py13_dispute_triage.integration_schemas import (
    CanonicalTriageScope,
    PY12TriageContext,
    TrustedTriageContext,
)
from .agents.py13_dispute_triage.schemas import TriageAssessmentRequest


class TriageRuntime(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request: TriageAssessmentRequest
    context: TrustedTriageContext
    governance: TrustedTriageGovernanceContext
    registry: TriageRuleRegistry
    handling_inputs: TriageHandlingInputs = TriageHandlingInputs()
    py05: PY05FinancialContext | None = None
    py07: PY07FinancialContext | None = None
    py08: PY08FinancialContext | None = None
    py11: PY11FinancialContext | None = None
    py12: PY12TriageContext | None = None


class TriageRuntimeProvider(Protocol):
    """Read-only server provider supplying pinned upstream outputs, governance bundles, and tier signals."""

    def __call__(
        self,
        session: Session,
        subject: str,
        scope: CanonicalTriageScope,
        assessment_id: UUID,
        evaluation_at: datetime,
        checked_at: datetime,
        body,
    ) -> TriageRuntime: ...


class TriageEvidenceProvider(Protocol):
    """Return True only when every referenced evidence identifier is accessible for subject and scope."""

    def __call__(
        self,
        session: Session,
        subject: str,
        scope: CanonicalTriageScope,
        references: frozenset[str],
        checked_at: datetime,
    ) -> bool: ...


class TriageGrantProvider(Protocol):
    """Optional external policy gate layered on top of DB-managed grants; never weakens DB grants."""

    def __call__(
        self,
        session: Session,
        subject: str,
        scope: CanonicalTriageScope,
        permission: str,
        checked_at: datetime,
    ) -> bool: ...


class TriageAssigneeProvider(Protocol):
    """Optional server policy verifying a target queue assignee's operational eligibility."""

    def __call__(
        self,
        session: Session,
        actor: str,
        assignee: str,
        scope: CanonicalTriageScope,
        action: str,
        checked_at: datetime,
    ) -> bool: ...
