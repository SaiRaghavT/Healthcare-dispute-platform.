"""FastAPI API routes for Agent A03 - Underpayment Detection."""

from __future__ import annotations

import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict


class IndependentExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db, get_session_factory
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_db_repository import (
    DatabaseContractualBenchmarkRepository,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_persistence import (
    TenantIsolationError,
    TenantMismatchError,
    TenantResolutionError,
    UnderpaymentAnalysisNotFoundError as PersistenceAnalysisNotFoundError,
    UnderpaymentPersistenceError,
    UnderpaymentProvenanceError,
    get_latest_assessment_for_analysis,
    get_underpayment_assessment_by_id,
    list_assessment_history_for_analysis,
    persist_underpayment_assessment,
)
from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import (
    UnderpaymentAnalysisNotFoundError,
    UnderpaymentService,
    UnderpaymentServiceError,
    UnderpaymentSnapshotInvalidError,
)
from backend.app.modules.provider_preidr.models.underpayment import (
    UnderpaymentAssessment,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    UnderpaymentAssessmentDetailResponse,
    UnderpaymentAssessmentHistoryResponse,
    UnderpaymentAssessmentRequest,
)
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditEventType,
    BusinessAuditOutcome,
    BusinessAuditResourceType,
    record_business_audit_event,
)
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.claim_owner_resolution import (
    ClaimOwnerNotFoundError,
    ClaimOwnerValidationError,
    resolve_analysis_owner,
)
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    A03MembershipAction,
    organization_membership_allows_a03,
)


router = APIRouter(
    prefix="/api/v1/provider-preidr",
    tags=["A03 - Underpayment Detection"],
)


def _safe_request_id(request: Request) -> str | None:
    request_id = request.headers.get("X-Request-ID")
    if request_id and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
        return request_id
    return None


def _authorize_a03_claim_owner(
    db: Session,
    principal: AuthPrincipal,
    *,
    action: A03MembershipAction,
    analysis_id: UUID,
) -> UUID:
    """Authorize access based on authoritative A02 claim ownership."""
    try:
        provider_organization_id = resolve_analysis_owner(db, analysis_id=analysis_id)
    except (ClaimOwnerNotFoundError, ClaimOwnerValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim analysis resource not found.",
        ) from exc

    if not organization_membership_allows_a03(
        db,
        user_id=principal.user_id,
        provider_organization_id=provider_organization_id,
        action=action,
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Underpayment assessment resource not found.",
        )

    return provider_organization_id


def _authorize_a03_assessment_owner(
    db: Session,
    principal: AuthPrincipal,
    *,
    action: A03MembershipAction,
    assessment_id: UUID,
) -> UUID:
    """Authorize access based on authoritative persisted assessment ownership."""
    provider_org_id = db.scalar(
        select(UnderpaymentAssessment.provider_organization_id).where(
            UnderpaymentAssessment.assessment_id == assessment_id
        )
    )
    if provider_org_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Underpayment assessment not found.",
        )

    if not organization_membership_allows_a03(
        db,
        user_id=principal.user_id,
        provider_organization_id=provider_org_id,
        action=action,
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Underpayment assessment not found.",
        )

    return provider_org_id


def _record_failed_execution(
    *,
    user_id: UUID,
    organization_id: UUID,
    resource_id: UUID,
    request: Request,
    error: Exception,
) -> None:
    """Record an execution failure audit event in an independent rollback-safe session."""
    failure_code = (
        "ANALYSIS_NOT_FOUND"
        if isinstance(error, (UnderpaymentAnalysisNotFoundError, PersistenceAnalysisNotFoundError))
        else "SNAPSHOT_INVALID"
        if isinstance(error, UnderpaymentSnapshotInvalidError)
        else "PROVENANCE_ERROR"
        if isinstance(error, UnderpaymentProvenanceError)
        else "TENANT_MISMATCH"
        if isinstance(error, (TenantMismatchError, TenantResolutionError, TenantIsolationError))
        else "UNDERPAYMENT_EXECUTION_FAILED"
    )
    audit_db = get_session_factory()()
    try:
        record_business_audit_event(
            audit_db,
            user_id=user_id,
            organization_id=organization_id,
            event_type=BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_EXECUTED,
            resource_type=BusinessAuditResourceType.ANALYSIS,
            resource_id=resource_id,
            request_id=_safe_request_id(request),
            outcome=BusinessAuditOutcome.FAILURE,
            metadata={
                "failure_code": failure_code,
            },
            request=request,
        )
        audit_db.commit()
    except Exception:
        audit_db.rollback()
        raise
    finally:
        audit_db.close()


def _execute_a03_for_analysis(
    analysis_id: UUID,
    request: Request,
    principal: AuthPrincipal,
    db: Session,
    include_puf_references: bool = True,
    analysis_kind: str = "LEGACY",
) -> UnderpaymentAssessmentDetailResponse:
    """Core execution logic for A03 Underpayment Assessment."""
    if analysis_kind == "CANONICAL_CLAIM":
        provider_org_id = _authorize_independent_owner(db, principal, analysis_id, "underpayment:execute")
    else:
        provider_org_id = _authorize_a03_claim_owner(
            db, principal, action="underpayment:execute", analysis_id=analysis_id
        )

    try:
        # 1. Resolve benchmarks from the live database repository
        benchmark_repo = DatabaseContractualBenchmarkRepository(
            db,
            organization_id=provider_org_id,
        )
        service = UnderpaymentService(benchmark_repository=benchmark_repo)

        # 2. Execute assessment against authoritative A02 snapshot
        assessment_response = service.assess_by_analysis_id(
            db,
            analysis_id=analysis_id,
            include_puf_references=include_puf_references,
            benchmark_repository=benchmark_repo,
            **({"analysis_kind": analysis_kind} if analysis_kind != "LEGACY" else {}),
        )

        # 3. Persist assessment atomically
        persisted, is_dup = persist_underpayment_assessment(
            db,
            assessment_response=assessment_response,
            provider_organization_id=provider_org_id,
            **({"analysis_kind": analysis_kind} if analysis_kind != "LEGACY" else {}),
        )
        # Assessment and its audit must succeed or roll back together. The audit
        # references the authoritative source analysis and contains no raw amounts.
        record_business_audit_event(
            db,
            user_id=principal.user_id,
            organization_id=provider_org_id,
            event_type=BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_EXECUTED,
            resource_type=BusinessAuditResourceType.ANALYSIS,
            resource_id=analysis_id,
            request_id=_safe_request_id(request),
            outcome=BusinessAuditOutcome.SUCCESS,
            metadata={
                "analysis_id": analysis_id,
                "analysis_version": persisted.analysis_version,
                "assessment_id": persisted.assessment_id,
                "assessment_version": persisted.assessment_version,
                "idempotent": is_dup,
                "finding_count": len(persisted.findings),
            },
            request=request,
        )
        response = UnderpaymentAssessmentDetailResponse.model_validate(persisted)
        db.commit()

        return response

    except (UnderpaymentAnalysisNotFoundError, PersistenceAnalysisNotFoundError) as exc:
        db.rollback()
        _record_failed_execution(
            user_id=principal.user_id,
            organization_id=provider_org_id,
            resource_id=analysis_id,
            request=request,
            error=exc,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    except (UnderpaymentSnapshotInvalidError, UnderpaymentProvenanceError) as exc:
        db.rollback()
        _record_failed_execution(
            user_id=principal.user_id,
            organization_id=provider_org_id,
            resource_id=analysis_id,
            request=request,
            error=exc,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except (TenantMismatchError, TenantResolutionError, TenantIsolationError) as exc:
        db.rollback()
        _record_failed_execution(
            user_id=principal.user_id,
            organization_id=provider_org_id,
            resource_id=analysis_id,
            request=request,
            error=exc,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    except UnderpaymentServiceError as exc:
        db.rollback()
        _record_failed_execution(
            user_id=principal.user_id,
            organization_id=provider_org_id,
            resource_id=analysis_id,
            request=request,
            error=exc,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except Exception as exc:
        db.rollback()
        _record_failed_execution(
            user_id=principal.user_id,
            organization_id=provider_org_id,
            resource_id=analysis_id,
            request=request,
            error=exc,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during underpayment assessment.",
        ) from exc


# ============================================================================
# API ENDPOINTS
# ============================================================================

@router.post(
    "/analysis/{analysis_id}/underpayment",
    response_model=UnderpaymentAssessmentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Execute underpayment assessment for a persisted A02 analysis",
    responses={
        200: {"description": "Underpayment assessment executed and persisted successfully."},
        400: {"description": "A02 analysis snapshot is incomplete or invalid."},
        401: {"description": "Authentication credentials missing or invalid."},
        403: {"description": "Insufficient permissions or unauthorized provider organization."},
        404: {"description": "A02 claim analysis not found."},
    },
)
def execute_underpayment_assessment(
    analysis_id: UUID,
    request: Request,
    include_puf_references: bool = Query(
        default=True,
        description="Whether to include contextual CMS PUF reference signals",
    ),
    principal: AuthPrincipal = Depends(require_permission("underpayment:execute")),
    db: Session = Depends(get_db),
) -> UnderpaymentAssessmentDetailResponse:
    """
    Explicitly invoke Agent A03 Underpayment Detection on a persisted completed A02 ClaimAnalysis.
    
    Verifies A02 completion status and snapshot integrity, resolves verified contractual benchmarks,
    detects contractual underpayments, persists an immutable assessment, and records business audit events.
    """
    return _execute_a03_for_analysis(
        analysis_id=analysis_id,
        request=request,
        principal=principal,
        db=db,
        include_puf_references=include_puf_references,
    )


@router.post(
    "/underpayment/assess",
    response_model=UnderpaymentAssessmentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Execute underpayment assessment via request payload",
    responses={
        200: {"description": "Underpayment assessment executed and persisted successfully."},
        400: {"description": "A02 analysis snapshot is incomplete or invalid."},
        401: {"description": "Authentication credentials missing or invalid."},
        403: {"description": "Insufficient permissions or unauthorized provider organization."},
        404: {"description": "A02 claim analysis not found."},
    },
)
def execute_underpayment_assessment_by_body(
    payload: UnderpaymentAssessmentRequest,
    request: Request,
    include_puf_references: bool = Query(
        default=True,
        description="Whether to include contextual CMS PUF reference signals",
    ),
    principal: AuthPrincipal = Depends(require_permission("underpayment:execute")),
    db: Session = Depends(get_db),
) -> UnderpaymentAssessmentDetailResponse:
    """Alternative POST endpoint accepting UnderpaymentAssessmentRequest schema."""
    return _execute_a03_for_analysis(
        analysis_id=payload.analysis_id,
        request=request,
        principal=principal,
        db=db,
        include_puf_references=include_puf_references,
    )


@router.get(
    "/underpayment/{assessment_id}",
    response_model=UnderpaymentAssessmentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve persisted underpayment assessment by ID",
    responses={
        200: {"description": "Underpayment assessment returned successfully."},
        401: {"description": "Authentication credentials missing or invalid."},
        403: {"description": "Insufficient permissions or unauthorized provider organization."},
        404: {"description": "Underpayment assessment not found."},
    },
)
def retrieve_assessment_by_id(
    assessment_id: UUID,
    request: Request,
    principal: AuthPrincipal = Depends(require_permission("underpayment:view")),
    db: Session = Depends(get_db),
) -> UnderpaymentAssessmentDetailResponse:
    """Retrieve an underpayment assessment by ID, strictly scoped to the caller's authorized provider organization."""
    provider_org_id = _authorize_a03_assessment_owner(
        db, principal, action="underpayment:view", assessment_id=assessment_id
    )

    record = get_underpayment_assessment_by_id(
        db,
        assessment_id=assessment_id,
        authorized_organization_id=provider_org_id,
    )
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Underpayment assessment not found.",
        )

    # Record view audit event
    try:
        record_business_audit_event(
            db,
            user_id=principal.user_id,
            organization_id=provider_org_id,
            event_type=BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_VIEWED,
            resource_type=BusinessAuditResourceType.UNDERPAYMENT_ASSESSMENT,
            resource_id=record.assessment_id,
            request_id=_safe_request_id(request),
            outcome=BusinessAuditOutcome.SUCCESS,
            metadata={
                "analysis_id": record.analysis_id,
                "assessment_version": record.assessment_version,
            },
            request=request,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return UnderpaymentAssessmentDetailResponse.model_validate(record)


@router.get(
    "/analysis/{analysis_id}/underpayment/latest",
    response_model=UnderpaymentAssessmentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve latest underpayment assessment for a claim analysis",
    responses={
        200: {"description": "Latest underpayment assessment returned successfully."},
        401: {"description": "Authentication credentials missing or invalid."},
        403: {"description": "Insufficient permissions or unauthorized provider organization."},
        404: {"description": "No underpayment assessment found for this analysis."},
    },
)
def retrieve_latest_assessment_for_analysis(
    analysis_id: UUID,
    request: Request,
    principal: AuthPrincipal = Depends(require_permission("underpayment:view")),
    db: Session = Depends(get_db),
) -> UnderpaymentAssessmentDetailResponse:
    """Retrieve the active latest underpayment assessment version for a claim analysis."""
    provider_org_id = _authorize_a03_claim_owner(
        db, principal, action="underpayment:view", analysis_id=analysis_id
    )

    record = get_latest_assessment_for_analysis(
        db,
        analysis_id=analysis_id,
        authorized_organization_id=provider_org_id,
    )
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No underpayment assessment found for this analysis.",
        )

    # Record view audit event
    try:
        record_business_audit_event(
            db,
            user_id=principal.user_id,
            organization_id=provider_org_id,
            event_type=BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_VIEWED,
            resource_type=BusinessAuditResourceType.UNDERPAYMENT_ASSESSMENT,
            resource_id=record.assessment_id,
            request_id=_safe_request_id(request),
            outcome=BusinessAuditOutcome.SUCCESS,
            metadata={
                "analysis_id": record.analysis_id,
                "assessment_version": record.assessment_version,
            },
            request=request,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return UnderpaymentAssessmentDetailResponse.model_validate(record)


@router.get(
    "/analysis/{analysis_id}/underpayment/history",
    response_model=UnderpaymentAssessmentHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve underpayment assessment version history for a claim analysis",
    responses={
        200: {"description": "Underpayment assessment history returned successfully."},
        401: {"description": "Authentication credentials missing or invalid."},
        403: {"description": "Insufficient permissions or unauthorized provider organization."},
        404: {"description": "Claim analysis not found."},
    },
)
def retrieve_assessment_history_for_analysis(
    analysis_id: UUID,
    request: Request,
    principal: AuthPrincipal = Depends(require_permission("underpayment:view")),
    db: Session = Depends(get_db),
) -> UnderpaymentAssessmentHistoryResponse:
    """Retrieve versioned underpayment assessments for a claim analysis in deterministic descending order."""
    provider_org_id = _authorize_a03_claim_owner(
        db, principal, action="underpayment:view", analysis_id=analysis_id
    )

    records = list_assessment_history_for_analysis(
        db,
        analysis_id=analysis_id,
        authorized_organization_id=provider_org_id,
    )

    # Record history-view audit event
    try:
        record_business_audit_event(
            db,
            user_id=principal.user_id,
            organization_id=provider_org_id,
            event_type=BusinessAuditEventType.A03_UNDERPAYMENT_HISTORY_VIEWED,
            resource_type=BusinessAuditResourceType.ANALYSIS,
            resource_id=analysis_id,
            request_id=_safe_request_id(request),
            outcome=BusinessAuditOutcome.SUCCESS,
            metadata={
                "returned_count": len(records),
            },
            request=request,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    items = [UnderpaymentAssessmentDetailResponse.model_validate(r) for r in records]
    return UnderpaymentAssessmentHistoryResponse(
        analysis_id=analysis_id,
        items=items,
        total=len(items),
    )



# Independent paths are explicit: never guess storage kind or fall back to disputes.
def _authorize_independent_owner(db, principal, analysis_id, action):
    from backend.app.modules.provider_preidr.services.A03_underpayment_detection.independent_analysis_snapshot import resolve_independent_owner
    try:
        owner = resolve_independent_owner(db, analysis_id)
    except LookupError:
        raise HTTPException(404, "Independent claim analysis not found.") from None
    if not organization_membership_allows_a03(db, user_id=principal.user_id,
            provider_organization_id=owner, action=action):
        raise HTTPException(404, "Independent claim analysis not found.")
    return owner


@router.post("/canonical-analysis/{analysis_id}/underpayment")
def execute_independent_underpayment(analysis_id: UUID, request: Request,
    payload: IndependentExecutionRequest,
    principal: AuthPrincipal = Depends(require_permission("underpayment:execute")),
    db: Session = Depends(get_db)):
    result = _execute_a03_for_analysis(analysis_id, request, principal, db,
        include_puf_references=False, analysis_kind="CANONICAL_CLAIM")
    return {**result.model_dump(mode="json"), "analysis_kind": "CANONICAL_CLAIM"}


@router.get("/canonical-analysis/{analysis_id}/underpayment/history")
@router.get("/canonical-analysis/{analysis_id}/underpayment/latest")
def read_independent_underpayment(analysis_id: UUID, request: Request,
    principal: AuthPrincipal = Depends(require_permission("underpayment:view")),
    db: Session = Depends(get_db)):
    from sqlalchemy.orm import selectinload
    owner = _authorize_independent_owner(db, principal, analysis_id, "underpayment:view")
    history = request.url.path.endswith("/history")
    query = select(UnderpaymentAssessment).options(selectinload(UnderpaymentAssessment.findings)).where(
        UnderpaymentAssessment.analysis_id == analysis_id,
        UnderpaymentAssessment.analysis_kind == "CANONICAL_CLAIM",
        UnderpaymentAssessment.provider_organization_id == owner)
    if not history:
        query = query.where(UnderpaymentAssessment.is_latest.is_(True))
    rows = list(db.scalars(query.order_by(UnderpaymentAssessment.assessment_version.desc())).all())
    if not rows and not history:
        raise HTTPException(404, "No independent assessment exists for this analysis.")
    record_business_audit_event(db, user_id=principal.user_id, organization_id=owner,
        event_type=BusinessAuditEventType.A03_UNDERPAYMENT_HISTORY_VIEWED,
        resource_type=BusinessAuditResourceType.ANALYSIS, resource_id=analysis_id,
        request_id=_safe_request_id(request), outcome=BusinessAuditOutcome.SUCCESS,
        metadata={"returned_count": len(rows)}, request=request)
    items = [{**UnderpaymentAssessmentDetailResponse.model_validate(row).model_dump(mode="json"),
              "analysis_kind": "CANONICAL_CLAIM"} for row in rows]
    db.commit()
    return {"analysis_id": analysis_id, "items": items} if history else items[0]
