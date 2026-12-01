"""Trusted dependency-injected server providers for PY-12; HTTP never supplies trust."""
from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from .agents.py12_financial_exposure.governance_schemas import FinancialRuleRegistry, TrustedFinancialGovernanceContext
from .agents.py12_financial_exposure.integration_schemas import (
    CanonicalFinancialScope,
    PY05FinancialContext,
    PY07FinancialContext,
    PY08FinancialContext,
    PY11FinancialContext,
    TrustedFinancialContext,
)
from .agents.py12_financial_exposure.schemas import FinancialAssessmentRequest


class FinancialRuntime(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    request: FinancialAssessmentRequest
    context: TrustedFinancialContext
    governance: TrustedFinancialGovernanceContext
    registry: FinancialRuleRegistry
    py05: tuple[PY05FinancialContext, ...] = ()
    py07: tuple[PY07FinancialContext, ...] = ()
    py08: tuple[PY08FinancialContext, ...] = ()
    py11: tuple[PY11FinancialContext, ...] = ()


class FinancialRuntimeProvider(Protocol):
    """Read-only provider returning current upstream contexts, governance policies, and rule registry."""

    def __call__(
        self,
        session: Session,
        subject: str,
        scope: CanonicalFinancialScope,
        assessment_id: UUID,
        evaluation_at: datetime,
        checked_at: datetime,
        body,
    ) -> FinancialRuntime: ...


class FinancialEvidenceProvider(Protocol):
    """Return True strictly when every referenced evidence item is currently authorized for subject/scope."""

    def __call__(
        self,
        session: Session,
        subject: str,
        scope: CanonicalFinancialScope,
        references: frozenset[str],
        checked_at: datetime,
    ) -> bool: ...


class FinancialGrantProvider(Protocol):
    """Optional extra policy check on top of database-managed grants; never weakens DB grants."""

    def __call__(
        self,
        session: Session,
        subject: str,
        scope: CanonicalFinancialScope,
        permission: str,
        checked_at: datetime,
    ) -> bool: ...
