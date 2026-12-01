"""Trusted server interfaces. No provider result is accepted from an HTTP body."""
from typing import Protocol
from uuid import UUID
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from .agents.py11_batching.schemas import BatchAssessmentRequest
from .agents.py11_batching.integration_schemas import CanonicalBatchScope, TrustedBatchContext, PY07BatchContext, PY08BatchContext
from .agents.py11_batching.governance_schemas import TrustedBatchGovernanceContext, BatchRuleRegistry


class BatchRuntime(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    request: BatchAssessmentRequest
    context: TrustedBatchContext
    governance: TrustedBatchGovernanceContext
    registry: BatchRuleRegistry
    py07: tuple[PY07BatchContext, ...] = ()
    py08: tuple[PY08BatchContext, ...] = ()


class BatchRuntimeProvider(Protocol):
    """Read-only provider of current upstream, releases, facts and source proofs.

    Repeated calls must read current authority, not replay a cached authorization.
    evaluation_at stays fixed; checked_at controls freshness/revocation checks.
    Implementations authorize upstream access for the supplied subject.
    """
    def __call__(self, session: Session, subject: str, scope: CanonicalBatchScope,
                 assessment_id: UUID, evaluation_at: datetime, checked_at: datetime) -> BatchRuntime: ...


class BatchEvidenceProvider(Protocol):
    """Return exactly True only when every reference is currently visible.

    Covers opaque/archive references as well as canonical documents. No refs
    are silently presumed public because they are not UUIDs.
    """
    def __call__(self, session: Session, subject: str, scope: CanonicalBatchScope,
                 references: frozenset[str], checked_at: datetime) -> bool: ...


class BatchGrantProvider(Protocol):
    """Optional trusted policy adapter, in addition to database-managed grants.

    Cannot bypass the local scoped grants or their revocation lock.
    """
    def __call__(self, session: Session, subject: str, scope: CanonicalBatchScope,
                 permission: str, checked_at: datetime) -> bool: ...
