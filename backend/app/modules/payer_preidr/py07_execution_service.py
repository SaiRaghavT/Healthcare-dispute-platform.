"""Explicit orchestration bridge; trust comes from JWT and current database grants."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable
from uuid import UUID

from .agents.py07_eligibility_pathway import run_py07
from .agents.py07_eligibility_pathway.schemas import EligibilityAssessmentRequest
from .py07_api_schemas import ExecuteAssessmentBody
from .py07_execution_schemas import PY07ExecutionMode, PY07ExecutionResult
from .py07_security import api_error, require_py07_subject
from .py07_db import open_py07_session


@dataclass(frozen=True)
class PY07ExecutionContext:
    """Server-owned dependencies, supplied out of band; never graph/HTTP payloads.

    A fresh session is opened inside the PY-07 node, not shared with parallel agents.
    Token verification and current scoped grants are checked on every retry.
    """
    token: str = field(repr=False)
    session_factory: Callable = field(default=open_py07_session, repr=False)
    clock: Callable = field(default=lambda: datetime.now(timezone.utc), repr=False)


def execute_controlled_py07(request, *, mode=PY07ExecutionMode.LEGACY_COMPATIBLE,
                           config=None, submission=None, context=None, idempotency_key=None):
    mode = PY07ExecutionMode(mode)
    request = EligibilityAssessmentRequest.model_validate(request)
    if mode == PY07ExecutionMode.LEGACY_COMPATIBLE:
        if submission is not None or idempotency_key is not None:
            raise api_error(422, "legacy_execution_options", "Governed options require governed execution mode.")
        return PY07ExecutionResult(mode=mode, eligibility=run_py07(request, config))
    if not isinstance(context, PY07ExecutionContext):
        raise api_error(401, "authentication_required", "Trusted execution context is required.")
    subject = require_py07_subject(context.token)
    if config is not None:
        raise api_error(422, "governed_configuration_rejected", "Legacy rule configuration cannot authorize governed execution.")
    if (not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128
            or idempotency_key != idempotency_key.strip()):
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank Idempotency-Key is required.")
    body = ExecuteAssessmentBody.model_validate(submission if submission is not None else {})
    if body.correlation_id is not None and body.correlation_id != request.correlation_id:
        raise api_error(422, "correlation_mismatch", "Submission correlation does not match orchestration.")
    body = body.model_copy(update={"correlation_id": request.correlation_id})
    from .py07_persistence_service import execute_assessment
    with context.session_factory() as session:
        stored = execute_assessment(session, subject, UUID(request.dispute_id), body,
                                    idempotency_key, context.clock, base_request=request, prepare_review=True)
    return PY07ExecutionResult(mode=mode, eligibility=stored.assessment.eligibility,
                               candidate_pathways=stored.assessment.candidate_pathways, persisted=stored)
