"""Protected PY-13 API for governed dispute triage, queues, maker-checker review, and immutable audit."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .agents.py13_dispute_triage.governance_schemas import HandlingTier
from .agents.py13_dispute_triage.queue_schemas import PY13QueueState, PY13QueueType
from .agents.py13_dispute_triage.schemas import PriorityLevel
from .py07_security import api_error
from .py13_api_schemas import (
    AssessTriageBody,
    CreateTriageReviewBody,
    TriageAssessmentView,
    TriageAuditEventView,
    TriageQueueQueryParams,
    TriageQueueTransitionBody,
    TriageQueueView,
    TriageReviewTransitionBody,
    TriageReviewView,
)
from .py13_db import get_py13_db
from .py13_persistence_service import (
    assess_triage_op,
    list_assessments_op,
    list_audit_events_op,
    list_queues_op,
    mutate_review_op,
    read_assessment_op,
    read_review_op,
    transition_queue_op,
)
from .py13_security import require_py13_subject

py13_app = FastAPI(title="PY-13 protected dispute triage, queue routing, and review", version="0.1.0")


def get_py13_clock():
    return lambda: datetime.now(timezone.utc)


def get_py13_runtime_provider():
    return None  # PRODUCTION_TRIAGE_REGISTRY is empty; governed bundles require trusted deployment providers.


def get_py13_evidence_provider():
    return None  # Missing visibility authority never authorizes evidence reads.


def get_py13_grant_provider():
    return None  # Database-managed dispute/member grants remain mandatory independently.


def get_py13_assignee_provider():
    return None  # Database-managed target assignee grants remain mandatory; optional external policy hooks here.


def idempotency_key(value: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
    if not value.strip() or value != value.strip():
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank Idempotency-Key header is required.")
    return value


@py13_app.exception_handler(HTTPException)
async def http_error(_request, exc):
    detail = (
        exc.detail
        if isinstance(exc.detail, dict)
        else {"code": "request_failed", "message": "Dispute triage operation could not complete."}
    )
    return JSONResponse(status_code=exc.status_code, content={"error": detail}, headers=exc.headers)


@py13_app.exception_handler(RequestValidationError)
async def invalid_input(_request, _exc):
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "invalid_input", "message": "Dispute triage request validation failed."}},
    )


@py13_app.exception_handler(SQLAlchemyError)
@py13_app.exception_handler(ValidationError)
@py13_app.exception_handler(ValueError)
async def unavailable(_request, _exc):
    return JSONResponse(
        status_code=503,
        content={
            "error": {
                "code": "triage_storage_unavailable",
                "message": "Dispute triage storage or trusted context is unavailable.",
            }
        },
    )


@py13_app.exception_handler(Exception)
async def failed(_request, _exc):
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "triage_operation_failed",
                "message": "Dispute triage operation could not complete.",
            }
        },
    )


Actor = Annotated[str, Depends(require_py13_subject)]
SessionDep = Annotated[object, Depends(get_py13_db)]
ClockDep = Annotated[object, Depends(get_py13_clock)]
EvidenceDep = Annotated[object, Depends(get_py13_evidence_provider)]
GrantsDep = Annotated[object, Depends(get_py13_grant_provider)]
RuntimeDep = Annotated[object, Depends(get_py13_runtime_provider)]
AssigneeDep = Annotated[object, Depends(get_py13_assignee_provider)]


@py13_app.post("/disputes/{dispute_id}/assessments", response_model=TriageAssessmentView, status_code=201)
def create_assessment(
    dispute_id: UUID,
    body: AssessTriageBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    runtime: RuntimeDep,
    key=Depends(idempotency_key),
):
    return assess_triage_op(
        session,
        actor,
        dispute_id,
        body,
        key,
        clock,
        runtime=runtime,
        evidence=evidence,
        grants=grants,
    )


@py13_app.get("/disputes/{dispute_id}/assessments", response_model=list[TriageAssessmentView])
def list_dispute_assessments(
    dispute_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
):
    return list_assessments_op(
        session, actor, dispute_id, clock, offset=offset, limit=limit, evidence=evidence, grants=grants
    )


@py13_app.get("/assessments/{assessment_id}", response_model=TriageAssessmentView)
def get_assessment(
    assessment_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
):
    return read_assessment_op(session, actor, assessment_id, clock, evidence=evidence, grants=grants)


@py13_app.post("/assessments/{assessment_id}/reviews", response_model=TriageReviewView, status_code=201)
def create_review(
    assessment_id: UUID,
    body: CreateTriageReviewBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    key=Depends(idempotency_key),
):
    return mutate_review_op(
        session,
        actor,
        assessment_id,
        key,
        clock,
        create_body=body,
        evidence=evidence,
        grants=grants,
    )


@py13_app.get("/reviews/{review_id}", response_model=TriageReviewView)
def get_review(
    review_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
):
    return read_review_op(session, actor, review_id, clock, evidence=evidence, grants=grants)


@py13_app.post("/reviews/{review_id}/transitions", response_model=TriageReviewView)
def transition_review(
    review_id: UUID,
    body: TriageReviewTransitionBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    key=Depends(idempotency_key),
):
    return mutate_review_op(
        session,
        actor,
        review_id,
        key,
        clock,
        transition_body=body,
        evidence=evidence,
        grants=grants,
    )


@py13_app.get("/disputes/{dispute_id}/queues", response_model=list[TriageQueueView])
def list_dispute_queues(
    dispute_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    queue_type: PY13QueueType | None = Query(default=None),
    queue_state: PY13QueueState | None = Query(default=None),
    assigned_to_reference: str | None = Query(default=None),
    priority: PriorityLevel | None = Query(default=None),
    handling_tier: HandlingTier | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
):
    params = TriageQueueQueryParams(
        queue_type=queue_type,
        queue_state=queue_state,
        assigned_to_reference=assigned_to_reference,
        priority=priority,
        handling_tier=handling_tier,
        offset=offset,
        limit=limit,
    )
    return list_queues_op(session, actor, dispute_id, params, clock, evidence=evidence, grants=grants)


@py13_app.post("/queues/{queue_entry_id}/transitions", response_model=TriageQueueView)
def transition_queue(
    queue_entry_id: UUID,
    body: TriageQueueTransitionBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    assignee: AssigneeDep,
    key=Depends(idempotency_key),
):
    return transition_queue_op(
        session,
        actor,
        queue_entry_id,
        body,
        key,
        clock,
        evidence=evidence,
        grants=grants,
        assignee=assignee,
    )


@py13_app.get("/disputes/{dispute_id}/audit-events", response_model=list[TriageAuditEventView])
def list_audit_events(
    dispute_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    grants: GrantsDep,
    assessment_id: UUID | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
):
    return list_audit_events_op(
        session,
        actor,
        dispute_id,
        clock,
        assessment_id=assessment_id,
        offset=offset,
        limit=limit,
        grants=grants,
    )
