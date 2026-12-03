"""Protected PY-16 IDR readiness, review, queue, and non-authorizing handoff routes."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .agents.py16_idr_readiness.handoff_service import PY16HandoffError
from .agents.py16_idr_readiness.queue_service import PY16QueueWorkflowError
from .agents.py16_idr_readiness.review_service import PY16ReviewWorkflowError
from .py07_security import api_error, utc
from .py16_api_schemas import (
    CreateQueueEntryBody,
    CreateReadinessAssessmentBody,
    CreateReviewPackageBody,
    PrepareDownstreamHandoffBody,
    QueueTransitionBody,
    RecordCorrectiveActionBody,
    RequestReassessmentBody,
    TransitionReviewBody,
)
from .py16_db import get_py16_db
from .py16_persistence_service import (
    create_assessment_op,
    create_queue_op,
    create_review_op,
    list_assessments_op,
    list_queues_op,
    prepare_handoff_op,
    read_assessment_op,
    read_audit_op,
    read_findings_op,
    read_history_op,
    record_corrective_action_op,
    request_reassessment_op,
    transition_queue_op,
    transition_review_op,
)
from .py16_security import require_py16_subject

py16_app = FastAPI(title="Protected PY-16 IDR readiness decision support", version="0.1.0")


def get_py16_clock():
    return lambda: datetime.now(timezone.utc)


def get_py16_runtime_provider():
    return None


def get_py16_provider_verifier():
    return None


def get_py16_evidence_provider():
    return None


def get_py16_policy_verifier():
    return None


def get_py16_grant_provider():
    return None


def key_header(value: str = Header(alias="Idempotency-Key", min_length=1, max_length=128)):
    if not value.strip() or value != value.strip():
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank Idempotency-Key is required.")
    return value


def operation_context(
    actor=Depends(require_py16_subject),
    session=Depends(get_py16_db),
    clock=Depends(get_py16_clock),
    runtime=Depends(get_py16_runtime_provider),
    provider=Depends(get_py16_provider_verifier),
    evidence=Depends(get_py16_evidence_provider),
    policy=Depends(get_py16_policy_verifier),
    grant=Depends(get_py16_grant_provider),
):
    now = clock()
    if now.tzinfo is None or now.utcoffset() is None:
        raise api_error(503, "clock_unavailable", "Trusted clock unavailable.")
    return {
        "session": session,
        "actor": actor,
        "now": utc(now),
        "clock": clock,
        "providers": (runtime, provider, evidence, policy),
        "grant_provider": grant,
    }


def _json_value(value):
    if isinstance(value, BaseModel):
        return _json_value(value.model_dump(mode="python"))
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (UUID, datetime, date)):
        return value.isoformat() if hasattr(value, "isoformat") else str(value)
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_value(v) for v in value]
    return value


def respond(value, status: int = 200):
    return JSONResponse(_json_value(value), status_code=status)


@py16_app.exception_handler(HTTPException)
async def http_error(_request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "request_failed", "message": "Readiness operation unavailable."}
    return JSONResponse({"error": detail}, status_code=exc.status_code, headers=exc.headers)


@py16_app.exception_handler(RequestValidationError)
async def invalid_input(_request, _exc):
    return JSONResponse({"error": {"code": "invalid_input", "message": "Readiness request validation failed."}}, status_code=422)


_WORKFLOW_STATUS = {
    "evidence_access_denied": 403,
    "evidence_revoked": 403,
    "forbidden_role": 403,
    "maker_checker_violation": 403,
    "unauthorized_assignee": 403,
    "grant_invalid": 404,
    "policy_revoked": 503,
    "provider_revoked": 503,
}


@py16_app.exception_handler(PY16ReviewWorkflowError)
@py16_app.exception_handler(PY16QueueWorkflowError)
@py16_app.exception_handler(PY16HandoffError)
async def workflow_error(_request, exc):
    code = getattr(exc, "code", "readiness_conflict")
    return JSONResponse(
        {"error": {"code": code, "message": "Readiness workflow constraint prevented this operation."}},
        status_code=_WORKFLOW_STATUS.get(code, 409),
    )


@py16_app.exception_handler(SQLAlchemyError)
@py16_app.exception_handler(ValidationError)
@py16_app.exception_handler(ValueError)
async def unavailable(_request, _exc):
    return JSONResponse(
        {"error": {"code": "readiness_unavailable", "message": "Readiness storage or trusted context unavailable."}},
        status_code=503,
    )


@py16_app.exception_handler(Exception)
async def failed(_request, _exc):
    return JSONResponse({"error": {"code": "readiness_failed", "message": "Readiness operation failed."}}, status_code=500)


@py16_app.post("/disputes/{dispute_id}/assessments", status_code=201)
def create_assessment(dispute_id: UUID, body: CreateReadinessAssessmentBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(create_assessment_op(dispute_id=dispute_id, body=body, key=key, **ctx), 201)


@py16_app.get("/disputes/{dispute_id}/assessments")
def list_assessments(dispute_id: UUID, ctx=Depends(operation_context)):
    return respond(list_assessments_op(ctx["session"], ctx["actor"], dispute_id, ctx["now"], ctx["providers"][2], ctx["grant_provider"], ctx["clock"]))


@py16_app.get("/assessments/{assessment_id}")
def get_assessment(assessment_id: UUID, ctx=Depends(operation_context)):
    return respond(read_assessment_op(ctx["session"], ctx["actor"], assessment_id, ctx["now"], ctx["providers"][2], ctx["grant_provider"], ctx["clock"]))


@py16_app.get("/assessments/{assessment_id}/findings")
def get_findings(assessment_id: UUID, ctx=Depends(operation_context)):
    return respond(read_findings_op(ctx["session"], ctx["actor"], assessment_id, ctx["now"], ctx["providers"][2], ctx["grant_provider"], ctx["clock"]))


@py16_app.post("/disputes/{dispute_id}/reviews", status_code=201)
def create_review(dispute_id: UUID, body: CreateReviewPackageBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(create_review_op(dispute_id=dispute_id, body=body, key=key, **ctx), 201)


@py16_app.post("/reviews/{review_id}/transitions")
def transition_review(review_id: UUID, body: TransitionReviewBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(transition_review_op(review_id=review_id, body=body, key=key, **ctx))


@py16_app.post("/assessments/{assessment_id}/corrective-actions", status_code=201)
def record_corrective_action(assessment_id: UUID, body: RecordCorrectiveActionBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(record_corrective_action_op(assessment_id=assessment_id, body=body, key=key, **ctx), 201)


@py16_app.post("/disputes/{dispute_id}/reassessments", status_code=201)
def request_reassessment(dispute_id: UUID, body: RequestReassessmentBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(request_reassessment_op(dispute_id=dispute_id, body=body, key=key, **ctx), 201)


@py16_app.get("/disputes/{dispute_id}/history")
def get_history(dispute_id: UUID, ctx=Depends(operation_context)):
    return respond(read_history_op(ctx["session"], ctx["actor"], dispute_id, ctx["now"], ctx["providers"][2], ctx["grant_provider"], ctx["clock"]))


@py16_app.post("/disputes/{dispute_id}/queues", status_code=201)
def create_queue(dispute_id: UUID, body: CreateQueueEntryBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(create_queue_op(dispute_id=dispute_id, body=body, key=key, **ctx), 201)


@py16_app.get("/disputes/{dispute_id}/queues")
def list_queues(dispute_id: UUID, ctx=Depends(operation_context)):
    return respond(list_queues_op(ctx["session"], ctx["actor"], dispute_id, ctx["now"], ctx["providers"][2], ctx["grant_provider"], ctx["clock"]))


@py16_app.post("/queues/{queue_entry_id}/transitions")
def transition_queue(queue_entry_id: UUID, body: QueueTransitionBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(transition_queue_op(queue_entry_id=queue_entry_id, body=body, key=key, **ctx))


@py16_app.post("/disputes/{dispute_id}/handoffs", status_code=201)
def prepare_handoff(dispute_id: UUID, body: PrepareDownstreamHandoffBody, key=Depends(key_header), ctx=Depends(operation_context)):
    return respond(prepare_handoff_op(dispute_id=dispute_id, body=body, key=key, **ctx), 201)


@py16_app.get("/disputes/{dispute_id}/audit-events")
def get_audit_events(dispute_id: UUID, ctx=Depends(operation_context)):
    return respond(read_audit_op(ctx["session"], ctx["actor"], dispute_id, ctx["now"], ctx["providers"][2], ctx["grant_provider"], ctx["clock"]))
