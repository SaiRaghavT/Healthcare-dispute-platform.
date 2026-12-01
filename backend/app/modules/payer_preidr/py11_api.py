"""Protected PY-11 assessments and human review; no client policy authority."""
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .py07_security import api_error
from .py11_api_schemas import AssessBatchBody, BatchAssessmentView, BatchReviewView, ReviewTransitionBody
from .py11_db import get_py11_db
from .py11_security import require_py11_subject
from .py11_persistence_service import assess_batches, read_assessment, list_assessments, read_review, mutate_review

py11_app = FastAPI(title='PY-11 protected batching assessments and review', version='0.1.0')


def get_py11_clock():
    return lambda: datetime.now(timezone.utc)


def get_py11_runtime_provider():
    return None  # Empty production registry; typed, authenticated providers are deployment prerequisites.


def get_py11_evidence_provider():
    return None  # Missing visibility authority never authorizes evidence reads.


def get_py11_grant_provider():
    return None  # Database-managed member grants are mandatory independently.


def idempotency_key(value: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)]):
    if not value.strip() or value != value.strip():
        raise api_error(422, 'invalid_idempotency_key', 'A nonblank idempotency key is required.')
    return value


@py11_app.exception_handler(HTTPException)
async def http_error(_request, exc):
    detail = exc.detail if isinstance(exc.detail, dict) else {'code': 'request_failed', 'message': 'Batching operation could not complete.'}
    return JSONResponse(status_code=exc.status_code, content={'error': detail}, headers=exc.headers)


@py11_app.exception_handler(RequestValidationError)
async def invalid_input(_request, _exc):
    return JSONResponse(status_code=422, content={'error': {'code': 'invalid_input', 'message': 'Batching request validation failed.'}})


@py11_app.exception_handler(SQLAlchemyError)
@py11_app.exception_handler(ValidationError)
@py11_app.exception_handler(ValueError)
async def unavailable(_request, _exc):
    return JSONResponse(status_code=503, content={'error': {'code': 'batching_storage_unavailable', 'message': 'Batching storage or trusted context is unavailable.'}})


@py11_app.exception_handler(Exception)
async def failed(_request, _exc):
    return JSONResponse(status_code=500, content={'error': {'code': 'batching_operation_failed', 'message': 'Batching operation could not complete.'}})


Actor = Annotated[str, Depends(require_py11_subject)]
Session = Annotated[object, Depends(get_py11_db)]
Clock = Annotated[object, Depends(get_py11_clock)]
Evidence = Annotated[object, Depends(get_py11_evidence_provider)]
Grants = Annotated[object, Depends(get_py11_grant_provider)]


@py11_app.post('/disputes/{dispute_id}/assessments', response_model=BatchAssessmentView, status_code=201)
def assess(dispute_id: UUID, body: AssessBatchBody, actor: Actor, session: Session, clock: Clock,
           evidence: Evidence, grants: Grants, key=Depends(idempotency_key), runtime=Depends(get_py11_runtime_provider)):
    return assess_batches(session, actor, dispute_id, body, key, clock, runtime=runtime, evidence=evidence, grants=grants)


@py11_app.get('/disputes/{dispute_id}/assessments', response_model=list[BatchAssessmentView])
def history(dispute_id: UUID, actor: Actor, session: Session, clock: Clock, evidence: Evidence, grants: Grants,
            offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
    return list_assessments(session, actor, dispute_id, clock, offset=offset, limit=limit, evidence=evidence, grants=grants)


@py11_app.get('/assessments/{assessment_id}', response_model=BatchAssessmentView)
def assessment(assessment_id: UUID, actor: Actor, session: Session, clock: Clock, evidence: Evidence, grants: Grants):
    return read_assessment(session, actor, assessment_id, clock, evidence=evidence, grants=grants)


@py11_app.post('/assessments/{assessment_id}/reviews', response_model=BatchReviewView, status_code=201)
def create_review(assessment_id: UUID, actor: Actor, session: Session, clock: Clock, evidence: Evidence,
                  grants: Grants, key=Depends(idempotency_key), runtime=Depends(get_py11_runtime_provider)):
    return mutate_review(session, actor, assessment_id, key, clock, evidence=evidence, grants=grants, runtime=runtime)


@py11_app.get('/reviews/{review_id}', response_model=BatchReviewView)
def review(review_id: UUID, actor: Actor, session: Session, clock: Clock, evidence: Evidence, grants: Grants):
    return read_review(session, actor, review_id, clock, evidence=evidence, grants=grants)


@py11_app.post('/reviews/{review_id}/transitions', response_model=BatchReviewView)
def transition(review_id: UUID, body: ReviewTransitionBody, actor: Actor, session: Session, clock: Clock,
               evidence: Evidence, grants: Grants, key=Depends(idempotency_key), runtime=Depends(get_py11_runtime_provider)):
    return mutate_review(session, actor, review_id, key, clock, body=body, evidence=evidence, grants=grants, runtime=runtime)
