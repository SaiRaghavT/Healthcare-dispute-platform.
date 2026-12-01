"""Isolated protected PY-07 HTTP surface; legacy dispute routes are unchanged."""
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from pydantic import ValidationError

from .py07_db import get_py07_db, get_py07_admin_db
from .py07_grant_schemas import GrantProvision, GrantRevoke, GrantView
from .py07_grant_service import change_grant, list_grants
from .py07_api_schemas import AssessmentResponse, CreateReviewBody, ExecuteAssessmentBody, ReviewResponse, TransitionReviewBody
from .py07_persistence_service import execute_assessment, read_assessment, create_review, read_review, transition_review
from .py07_security import api_error, require_py07_subject


py07_app = FastAPI(title="PY-07 protected assessments and human review", version="0.1.0")


def get_py07_clock():
    return lambda: datetime.now(timezone.utc)


def get_py07_evidence_provider():
    # A trusted server integration must install this dependency. HTTP input cannot.
    return None


def get_py07_grant_recipient_verifier():
    return None  # Trusted IdP/directory integration only; never HTTP-supplied.


def idempotency_key(value: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
    if value != value.strip() or not value.strip():
        raise api_error(422, "invalid_idempotency_key", "A nonblank Idempotency-Key is required.")
    return value


@py07_app.exception_handler(HTTPException)
async def http_error(_request, exc):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "request_failed", "message": "Request could not complete."}
    return JSONResponse(status_code=exc.status_code, content={"error": detail}, headers=exc.headers)


@py07_app.exception_handler(RequestValidationError)
async def validation_error(_request, _exc):
    return JSONResponse(status_code=422, content={"error": {"code": "invalid_input", "message": "Request validation failed."}})


@py07_app.exception_handler(SQLAlchemyError)
@py07_app.exception_handler(ValidationError)
async def unavailable(_request, _exc):
    return JSONResponse(status_code=503, content={"error": {"code": "persistence_unavailable", "message": "PY-07 persistence is unavailable."}})


@py07_app.exception_handler(Exception)
async def unexpected(_request, _exc):
    return JSONResponse(status_code=500, content={"error": {"code": "operation_failed", "message": "PY-07 operation could not complete."}})


@py07_app.post("/disputes/{dispute_id}/assessments", response_model=AssessmentResponse, status_code=201)
def execute(dispute_id: UUID, body: ExecuteAssessmentBody, subject=Depends(require_py07_subject),
            key=Depends(idempotency_key), session: Session = Depends(get_py07_db), clock=Depends(get_py07_clock)):
    return execute_assessment(session, subject, dispute_id, body, key, clock)


@py07_app.get("/assessments/{assessment_id}", response_model=AssessmentResponse)
def assessment(assessment_id: UUID, subject=Depends(require_py07_subject), session: Session = Depends(get_py07_db), clock=Depends(get_py07_clock)):
    return read_assessment(session, subject, assessment_id, clock)


@py07_app.post("/assessments/{assessment_id}/reviews", response_model=ReviewResponse, status_code=201)
def new_review(assessment_id: UUID, body: CreateReviewBody = Body(default_factory=CreateReviewBody),
               subject=Depends(require_py07_subject), key=Depends(idempotency_key),
               session: Session = Depends(get_py07_db), clock=Depends(get_py07_clock)):
    return create_review(session, subject, assessment_id, key, clock)


@py07_app.get("/reviews/{review_id}", response_model=ReviewResponse)
def review(review_id: UUID, subject=Depends(require_py07_subject), session: Session = Depends(get_py07_db), clock=Depends(get_py07_clock)):
    return read_review(session, subject, review_id, clock)


@py07_app.post("/reviews/{review_id}/transitions", response_model=ReviewResponse)
def transition(review_id: UUID, body: TransitionReviewBody, subject=Depends(require_py07_subject), key=Depends(idempotency_key),
               session: Session = Depends(get_py07_db), clock=Depends(get_py07_clock), provider=Depends(get_py07_evidence_provider)):
    return transition_review(session, subject, review_id, body, key, clock, provider)


@py07_app.get("/disputes/{dispute_id}/grants", response_model=tuple[GrantView,...])
def grants(dispute_id: UUID, subject=Depends(require_py07_subject), session: Session=Depends(get_py07_admin_db),
           clock=Depends(get_py07_clock), offset: int=Query(default=0,ge=0), limit: int=Query(default=100,ge=1,le=100)):
    return list_grants(session,subject,dispute_id,clock,offset=offset,limit=limit)


@py07_app.post("/disputes/{dispute_id}/grants", response_model=GrantView)
def provision_grant(dispute_id: UUID, body: GrantProvision, subject=Depends(require_py07_subject),
                    key=Depends(idempotency_key), session: Session=Depends(get_py07_admin_db),
                    clock=Depends(get_py07_clock), verifier=Depends(get_py07_grant_recipient_verifier)):
    return change_grant(session,subject,dispute_id,body,key,clock,recipient_verifier=verifier)


@py07_app.post("/disputes/{dispute_id}/grants/revoke", response_model=GrantView)
def revoke_grant(dispute_id: UUID, body: GrantRevoke, subject=Depends(require_py07_subject),
                 key=Depends(idempotency_key), session: Session=Depends(get_py07_admin_db), clock=Depends(get_py07_clock)):
    return change_grant(session,subject,dispute_id,body,key,clock,revoke=True)
