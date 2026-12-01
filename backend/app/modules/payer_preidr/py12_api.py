"""Protected PY-12 API for financial exposure assessments and maker-checker review."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from .py07_security import api_error
from .py12_api_schemas import (
    AssessFinancialBody,
    CreateFinancialReviewBody,
    FinancialAssessmentView,
    FinancialReviewTransitionBody,
    FinancialReviewView,
)
from .py12_db import get_py12_db
from .py12_persistence_service import (
    assess_financial_exposure_op,
    list_assessments_op,
    mutate_review_op,
    read_assessment_op,
    read_review_op,
)
from .py12_security import require_py12_subject

py12_app = FastAPI(title="PY-12 protected financial exposure assessments and review", version="0.1.0")


def get_py12_clock():
    return lambda: datetime.now(timezone.utc)


def get_py12_runtime_provider():
    return None  # PRODUCTION_FINANCIAL_REGISTRY is empty; governed bundles require trusted deployment providers.


def get_py12_evidence_provider():
    return None  # Missing visibility authority never authorizes evidence reads.


def get_py12_grant_provider():
    return None  # Database-managed dispute/member grants remain mandatory independently.


def idempotency_key(value: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]):
    if not value.strip() or value != value.strip():
        raise api_error(422, "invalid_idempotency_key", "A bounded nonblank Idempotency-Key header is required.")
    return value


@py12_app.exception_handler(HTTPException)
async def http_error(_request, exc):
    detail = (
        exc.detail
        if isinstance(exc.detail, dict)
        else {"code": "request_failed", "message": "Financial exposure operation could not complete."}
    )
    return JSONResponse(status_code=exc.status_code, content={"error": detail}, headers=exc.headers)


@py12_app.exception_handler(RequestValidationError)
async def invalid_input(_request, _exc):
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "invalid_input", "message": "Financial exposure request validation failed."}},
    )


@py12_app.exception_handler(SQLAlchemyError)
@py12_app.exception_handler(ValidationError)
@py12_app.exception_handler(ValueError)
async def unavailable(_request, _exc):
    return JSONResponse(
        status_code=503,
        content={
            "error": {
                "code": "financial_storage_unavailable",
                "message": "Financial exposure storage or trusted context is unavailable.",
            }
        },
    )


@py12_app.exception_handler(Exception)
async def failed(_request, _exc):
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "financial_operation_failed",
                "message": "Financial exposure operation could not complete.",
            }
        },
    )


Actor = Annotated[str, Depends(require_py12_subject)]
SessionDep = Annotated[object, Depends(get_py12_db)]
ClockDep = Annotated[object, Depends(get_py12_clock)]
EvidenceDep = Annotated[object, Depends(get_py12_evidence_provider)]
GrantsDep = Annotated[object, Depends(get_py12_grant_provider)]
RuntimeDep = Annotated[object, Depends(get_py12_runtime_provider)]


@py12_app.post("/disputes/{dispute_id}/assessments", response_model=FinancialAssessmentView, status_code=201)
def create_assessment(
    dispute_id: UUID,
    body: AssessFinancialBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    runtime: RuntimeDep,
    key=Depends(idempotency_key),
):
    return assess_financial_exposure_op(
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


@py12_app.get("/disputes/{dispute_id}/assessments", response_model=list[FinancialAssessmentView])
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


@py12_app.get("/assessments/{assessment_id}", response_model=FinancialAssessmentView)
def get_assessment(
    assessment_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
):
    return read_assessment_op(session, actor, assessment_id, clock, evidence=evidence, grants=grants)


@py12_app.post("/assessments/{assessment_id}/reviews", response_model=FinancialReviewView, status_code=201)
def create_review(
    assessment_id: UUID,
    body: CreateFinancialReviewBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    runtime: RuntimeDep,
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
        runtime=runtime,
    )


@py12_app.get("/reviews/{review_id}", response_model=FinancialReviewView)
def get_review(
    review_id: UUID,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
):
    return read_review_op(session, actor, review_id, clock, evidence=evidence, grants=grants)


@py12_app.post("/reviews/{review_id}/transitions", response_model=FinancialReviewView)
def transition_review(
    review_id: UUID,
    body: FinancialReviewTransitionBody,
    actor: Actor,
    session: SessionDep,
    clock: ClockDep,
    evidence: EvidenceDep,
    grants: GrantsDep,
    runtime: RuntimeDep,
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
        runtime=runtime,
    )
