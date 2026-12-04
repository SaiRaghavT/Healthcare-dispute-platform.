"""FastAPI API routes for Agent A02 - Claim Analysis."""

import re
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db, get_session_factory
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.services.A03_underpayment_detection.claim_owner_resolution import (
    ClaimOwnerNotFoundError,
    ClaimOwnerValidationError,
    resolve_analysis_owner,
    resolve_canonical_claim_owner,
    resolve_staged_claim_owner,
)
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    A02MembershipAction,
    organization_membership_allows_a02,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_readiness import (
    load_canonical_a02_readiness,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
)
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditContext,
    BusinessAuditEventType,
    BusinessAuditOutcome,
    BusinessAuditResourceType,
    record_business_audit_event,
)

from backend.app.modules.provider_preidr.schemas.api import (
    ClaimAnalysisHistoryResponse,
    ClaimAnalysisResponse,
)
from backend.app.modules.provider_preidr.schemas.orchestration import (
    A02PipelineResult,
)

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_orchestrator import (
    run_a02_analysis_pipeline,
)

from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    SourceClaimNotFoundError,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.source_adapter import (
    CanonicalClaimNotApprovedError,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_queries import (
    get_analysis_by_id,
    get_latest_claim_analysis,
    list_claim_analysis_history,
)


from backend.app.modules.provider_preidr.api.canonical_storage import require_storage
from backend.app.modules.provider_preidr.models import CanonicalClaim, CanonicalClaimAnalysis
from backend.app.modules.provider_preidr.services.A02_claim_analysis import canonical_analysis_service


router = APIRouter(
    prefix="/api/v1/provider-preidr",
    tags=["A02 - Claim Analysis"],
)


def _require_analysis(
    result: ClaimAnalysisResponse | None,
    detail: str,
) -> ClaimAnalysisResponse:
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail,
        )
    return result


def _authorize_claim_owner(
    db: Session,
    principal: AuthPrincipal,
    *,
    action: A02MembershipAction,
    staged_intake_id: UUID | None = None,
    canonical_claim_id: UUID | None = None,
    analysis_id: UUID | None = None,
) -> UUID:
    """Require membership in the exact provider organization owning source."""
    try:
        if analysis_id is not None:
            provider_organization_id = resolve_analysis_owner(
                db, analysis_id=analysis_id
            )
        elif staged_intake_id is not None:
            provider_organization_id = resolve_staged_claim_owner(
                db, intake_id=staged_intake_id
            )
        elif canonical_claim_id is not None:
            provider_organization_id = resolve_canonical_claim_owner(
                db, dispute_claim_id=canonical_claim_id
            )
        else:
            raise ValueError("A claim source is required for authorization.")
    except (ClaimOwnerNotFoundError, ClaimOwnerValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim analysis resource not found.",
        ) from exc

    if not organization_membership_allows_a02(
        db,
        user_id=principal.user_id,
        provider_organization_id=provider_organization_id,
        action=action,
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim analysis resource not found.",
        )
    return provider_organization_id


def _safe_request_id(request: Request) -> str | None:
    request_id = request.headers.get("X-Request-ID")
    if request_id and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
        return request_id
    return None


def _verify_canonical_approval(db: Session, dispute_claim_id: UUID) -> None:
    """Require canonical eligibility and accepted remittance."""
    readiness = load_canonical_a02_readiness(db, [dispute_claim_id]).get(
        dispute_claim_id
    )
    if readiness is None or not readiness.eligible:
        detail = readiness.reason if readiness else "A02 readiness could not be verified."
        raise CanonicalClaimNotApprovedError(
            f"dispute_claim {dispute_claim_id} is not eligible for A02: {detail}"
        )

    # Load the exact accepted evidence snapshot used by A02 persistence. Any
    # exception is a verification failure; it must not fall through to stored
    # canonical amount or adjustment columns.
    try:
        remittance = accepted_remittance_snapshot(
            db, source_type="CANONICAL", source_id=dispute_claim_id
        )
    except Exception as exc:
        db.rollback()
        raise CanonicalClaimNotApprovedError(
            f"dispute_claim {dispute_claim_id} remittance evidence could not be verified."
        ) from exc
    if not remittance.get("active_adjudications"):
        reason = next(
            (
                item.get("reason")
                for item in remittance.get("excluded_evidence", [])
                if item.get("reason")
            ),
            "NO_ACCEPTED_ACTIVE_ADJUDICATION",
        )
        raise CanonicalClaimNotApprovedError(
            f"dispute_claim {dispute_claim_id} remittance evidence is not accepted ({reason})."
        )


def _record_failed_execution(
    context: BusinessAuditContext,
    *,
    source_type: str,
    error: Exception,
) -> None:
    """Persist a rollback-only execution failure in an independent session."""
    if context.audit_committed:
        return
    failure_code = (
        "SOURCE_CLAIM_NOT_FOUND"
        if isinstance(error, SourceClaimNotFoundError)
        else "ANALYSIS_VALIDATION_FAILED"
        if isinstance(error, ValueError)
        else "ANALYSIS_EXECUTION_FAILED"
    )
    audit_db = get_session_factory()()
    try:
        record_business_audit_event(
            audit_db,
            user_id=context.user_id,
            organization_id=context.organization_id,
            event_type=BusinessAuditEventType.A02_ANALYSIS_EXECUTED,
            resource_type=context.resource_type,
            resource_id=context.resource_id,
            request_id=context.request_id,
            outcome=BusinessAuditOutcome.FAILURE,
            metadata={"failure_code": failure_code, "source_type": source_type},
            request=context.request,
        )
        audit_db.commit()
    except Exception:
        audit_db.rollback()
        raise
    finally:
        audit_db.close()


def _run_execution_with_audit(
    db: Session,
    *,
    context: BusinessAuditContext,
    source_type: str,
    **source_kwargs,
) -> A02PipelineResult:
    idempotency_key = source_kwargs.pop("idempotency_key", None)
    extra_details = dict(source_kwargs.pop("extra_details", None) or {})
    if idempotency_key:
        extra_details["idempotency_key"] = idempotency_key
    try:
        return run_a02_analysis_pipeline(
            db=db,
            business_audit_context=context,
            extra_details=extra_details or None,
            **source_kwargs,
        )
    except Exception as execution_error:
        db.rollback()
        try:
            _record_failed_execution(
                context, source_type=source_type, error=execution_error
            )
        except Exception as audit_error:
            raise audit_error from execution_error
        raise


@router.post(
    "/claim-intakes/{intake_id}/analysis",
    response_model=A02PipelineResult,
    status_code=status.HTTP_200_OK,
    summary="Run DIAGNOSTIC PREVIEW analysis for a staged claim",
    description=(
        "**DIAGNOSTIC PREVIEW ONLY.** Runs A02 analysis against a staged (pre-approval) "
        "claim_intake record. This route is for pre-approval diagnostics and review; it does "
        "NOT produce authoritative production analysis results. "
        "For production analysis, promote the claim through the A01 approval workflow first "
        "and then use POST /dispute-claims/{dispute_claim_id}/analysis on the canonical record."
    ),
)
def analyze_staged_claim(
    intake_id: UUID,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: AuthPrincipal = Depends(require_permission("analysis:execute")),
    db: Session = Depends(get_db),
):
    provider_organization_id = _authorize_claim_owner(
        db, principal, action="analysis:execute", staged_intake_id=intake_id
    )
    audit_context = BusinessAuditContext(
        user_id=principal.user_id,
        organization_id=provider_organization_id,
        resource_type=BusinessAuditResourceType.STAGED_CLAIM,
        resource_id=intake_id,
        request_id=_safe_request_id(request),
        request=request,
    )
    try:
        result = _run_execution_with_audit(
            db,
            context=audit_context,
            source_type="STAGED",
            intake_id=intake_id,
            idempotency_key=idempotency_key,
        )
        # Inject the diagnostic-preview warning so callers are never confused
        # about the authoritative status of staged analysis results.
        diagnostic_warning = (
            "DIAGNOSTIC_PREVIEW: This analysis was run against a staged (pre-approval) "
            "claim_intake record and is NOT an authoritative production result. "
            "To obtain a production analysis, complete the A01 approval workflow and "
            "run analysis against the canonical dispute_claim record."
        )
        if diagnostic_warning not in result.warnings:
            result = result.model_copy(
                update={"warnings": [diagnostic_warning, *result.warnings]}
            )
        return result
    except SourceClaimNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post(
    "/dispute-claims/{dispute_claim_id}/analysis",
    response_model=A02PipelineResult,
    status_code=status.HTTP_200_OK,
    summary="Run analysis for a canonical dispute claim",
)
def analyze_canonical_claim(
    dispute_claim_id: UUID,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: AuthPrincipal = Depends(require_permission("analysis:execute")),
    db: Session = Depends(get_db),
):
    provider_organization_id = _authorize_claim_owner(
        db,
        principal,
        action="analysis:execute",
        canonical_claim_id=dispute_claim_id,
    )
    audit_context = BusinessAuditContext(
        user_id=principal.user_id,
        organization_id=provider_organization_id,
        resource_type=BusinessAuditResourceType.DISPUTE_CLAIM,
        resource_id=dispute_claim_id,
        request_id=_safe_request_id(request),
        request=request,
    )
    # Verify A01 approval chain before running production A02 analysis.
    try:
        _verify_canonical_approval(db, dispute_claim_id)
    except CanonicalClaimNotApprovedError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    try:
        return _run_execution_with_audit(
            db,
            context=audit_context,
            source_type="CANONICAL",
            dispute_claim_id=dispute_claim_id,
            idempotency_key=idempotency_key,
        )
    except SourceClaimNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get(
    "/analysis/{analysis_id}",
    response_model=ClaimAnalysisResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve persisted analysis by ID",
    responses={
        200: {"description": "Claim analysis returned successfully."},
        404: {"description": "Claim analysis not found."},
    },
)
def retrieve_analysis_by_id(
    analysis_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("analysis:view")),
    db: Session = Depends(get_db),
):
    _authorize_claim_owner(
        db, principal, action="analysis:view", analysis_id=analysis_id
    )
    return _require_analysis(
        get_analysis_by_id(db, analysis_id),
        "Claim analysis not found.",
    )


@router.get(
    "/claim-intakes/{intake_id}/analysis/latest",
    response_model=ClaimAnalysisResponse | None,
    status_code=status.HTTP_200_OK,
    summary="Retrieve latest analysis for a staged claim",
    responses={
        200: {"description": "Latest staged claim analysis returned successfully."},
    },
)
def retrieve_latest_staged_analysis(
    intake_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("analysis:view")),
    db: Session = Depends(get_db),
):
    _authorize_claim_owner(
        db, principal, action="analysis:view", staged_intake_id=intake_id
    )
    return get_latest_claim_analysis(
        db,
        source_type="STAGED",
        source_id=intake_id,
    )


@router.get(
    "/dispute-claims/{dispute_claim_id}/analysis/latest",
    response_model=ClaimAnalysisResponse | None,
    status_code=status.HTTP_200_OK,
    summary="Retrieve latest analysis for a canonical dispute claim",
    responses={
        200: {"description": "Latest canonical claim analysis returned successfully."},
    },
)
def retrieve_latest_canonical_analysis(
    dispute_claim_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("analysis:view")),
    db: Session = Depends(get_db),
):
    _authorize_claim_owner(
        db,
        principal,
        action="analysis:view",
        canonical_claim_id=dispute_claim_id,
    )
    return get_latest_claim_analysis(
        db,
        source_type="CANONICAL",
        source_id=dispute_claim_id,
    )


@router.get(
    "/claim-intakes/{intake_id}/analysis/history",
    response_model=ClaimAnalysisHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve analysis version history for a staged claim",
    responses={
        200: {"description": "Staged claim analysis history returned successfully."},
    },
)
def retrieve_staged_analysis_history(
    intake_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("analysis:view")),
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of analysis records to return.",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Number of analysis records to skip.",
    ),
    db: Session = Depends(get_db),
):
    _authorize_claim_owner(
        db, principal, action="analysis:view", staged_intake_id=intake_id
    )
    return list_claim_analysis_history(
        db,
        source_type="STAGED",
        source_id=intake_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/dispute-claims/{dispute_claim_id}/analysis/history",
    response_model=ClaimAnalysisHistoryResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve analysis version history for a canonical dispute claim",
    responses={
        200: {"description": "Canonical claim analysis history returned successfully."},
    },
)
def retrieve_canonical_analysis_history(
    dispute_claim_id: UUID,
    principal: AuthPrincipal = Depends(require_permission("analysis:view")),
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
        description="Maximum number of analysis records to return.",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Number of analysis records to skip.",
    ),
    db: Session = Depends(get_db),
):
    _authorize_claim_owner(
        db,
        principal,
        action="analysis:view",
        canonical_claim_id=dispute_claim_id,
    )
    return list_claim_analysis_history(
        db,
        source_type="CANONICAL",
        source_id=dispute_claim_id,
        limit=limit,
        offset=offset,
    )


def _authorize_registered_provider(db, principal, provider_id, action):
    if not organization_membership_allows_a02(
        db, user_id=principal.user_id, provider_organization_id=provider_id, action=action,
    ):
        raise HTTPException(404, "Provider claim resource not found.")


class NoSourcePayload(BaseModel):
    """Execution accepts no client-supplied replacement financial or source data."""
    model_config = ConfigDict(extra="forbid")


def serialize_analysis(row):
    return {**row.result, "analysis_id": row.analysis_id,
            "analysis_version": row.analysis_version, "created_at": row.created_at,
            "review_status": row.review_status}


@router.post("/organizations/{provider_id}/canonical-claims/{claim_id}/analysis")
def analyze_claim(provider_id: UUID, claim_id: UUID, request: Request,
                  payload: NoSourcePayload | None = Body(default=None),
                  principal: AuthPrincipal = Depends(require_permission("analysis:execute")), db: Session = Depends(get_db)):
    _authorize_registered_provider(db, principal, provider_id, "analysis:execute")
    require_storage(db)
    try:
        return serialize_analysis(canonical_analysis_service.analyze_registered_claim(
            db, canonical_claim_id=claim_id, provider_id=provider_id, user_id=principal.user_id, request=request,
        ))
    except LookupError:
        raise HTTPException(404, "Canonical claim not found.") from None
    except canonical_analysis_service.RemittanceRequired as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError:
        raise HTTPException(422, "Registered claim data is not suitable for analysis.") from None


@router.get("/organizations/{provider_id}/canonical-claims/{claim_id}/analysis/history")
def analysis_history(provider_id: UUID, claim_id: UUID,
                     principal: AuthPrincipal = Depends(require_permission("analysis:view")), db: Session = Depends(get_db)):
    _authorize_registered_provider(db, principal, provider_id, "analysis:view")
    require_storage(db)
    owner = db.scalar(select(CanonicalClaim).where(CanonicalClaim.canonical_claim_id == claim_id,
                                                   CanonicalClaim.provider_organization_id == provider_id))
    if owner is None:
        raise HTTPException(404, "Canonical claim not found.")
    rows = db.scalars(select(CanonicalClaimAnalysis).where(CanonicalClaimAnalysis.canonical_claim_id == claim_id)
                      .order_by(CanonicalClaimAnalysis.analysis_version.desc()).limit(100)).all()
    return {"canonical_claim_id": claim_id, "items": [serialize_analysis(row) for row in rows]}
