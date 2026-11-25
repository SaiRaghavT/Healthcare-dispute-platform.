"""Protected additive PY-08 surface; no client-supplied rules or trusted events."""
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .py07_security import api_error
from .py08_api_schemas import AssessDeadlineBody, DeadlineAssessmentView, DeadlineMonitorItem, MonitorStatus
from .py08_db import get_py08_db
from .py08_security import require_py08_subject
from .py08_persistence_service import assess_deadlines, read_assessment, monitor_deadlines

py08_app = FastAPI(title="PY-08 protected deadline assessments", version="0.1.0")


def get_py08_clock():
    return lambda: datetime.now(timezone.utc)


def get_py08_source_provider():
    return None  # Trusted scoped source/coverage integration, never HTTP input.


def get_py08_policy_provider():
    return None  # Empty production policy; no legal periods or approvals inferred.


def idempotency_key(value: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
    if not value.strip() or value != value.strip():
        raise api_error(422, "invalid_idempotency_key", "A nonblank idempotency key is required.")
    return value


@py08_app.exception_handler(HTTPException)
async def http_error(_request, exc):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "request_failed", "message": "Request could not complete."}
    return JSONResponse(status_code=exc.status_code, content={"error": detail}, headers=exc.headers)


@py08_app.exception_handler(RequestValidationError)
async def invalid_input(_request, _exc):
    return JSONResponse(status_code=422, content={"error": {"code": "invalid_input", "message": "Deadline request validation failed."}})


@py08_app.exception_handler(SQLAlchemyError)
@py08_app.exception_handler(ValidationError)
@py08_app.exception_handler(ValueError)
async def unavailable(_request, _exc):
    return JSONResponse(status_code=503, content={"error": {"code": "deadline_storage_unavailable", "message": "Deadline storage is unavailable."}})


@py08_app.exception_handler(Exception)
async def failed(_request, _exc):
    return JSONResponse(status_code=500, content={"error": {"code": "deadline_operation_failed", "message": "Deadline operation could not complete."}})


@py08_app.post("/disputes/{dispute_id}/assessments", response_model=DeadlineAssessmentView, status_code=201)
def assess(dispute_id: UUID, body: AssessDeadlineBody, actor=Depends(require_py08_subject),
           key=Depends(idempotency_key), session=Depends(get_py08_db), clock=Depends(get_py08_clock),
           sources=Depends(get_py08_source_provider), policy=Depends(get_py08_policy_provider)):
    return assess_deadlines(session, actor, dispute_id, body, key, clock, source_provider=sources, policy_provider=policy)


@py08_app.get("/assessments/{assessment_id}", response_model=DeadlineAssessmentView)
def assessment(assessment_id: UUID, actor=Depends(require_py08_subject), session=Depends(get_py08_db), clock=Depends(get_py08_clock)):
    return read_assessment(session, actor, assessment_id, clock)


@py08_app.get("/disputes/{dispute_id}/deadlines", response_model=list[DeadlineMonitorItem])
def deadlines(dispute_id: UUID, claim_id: UUID, negotiation_cycle_id: str = Query(min_length=1, max_length=128),
              line_id: UUID | None = None, status: MonitorStatus | None = None,
              offset: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=100),
              actor=Depends(require_py08_subject), session=Depends(get_py08_db), clock=Depends(get_py08_clock)):
    return monitor_deadlines(session, actor, dispute_id, claim_id, line_id, negotiation_cycle_id, clock,
                              status=status, offset=offset, limit=limit)
