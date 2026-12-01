"""FastAPI router for Provider Pre-IDR Agent Workflow Orchestration."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.assessment_repository import resolve_workflow_events
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.graph.preparation import PreparationRequest
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    organization_membership_allows_a02,
    organization_membership_allows_a03,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext, get_provider_context, require_active_dispute_party,
)
from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState
from backend.app.modules.provider_preidr.graph.workflow import (
    build_provider_preidr_graph,
)

router = APIRouter(
    prefix="/workflow",
    tags=["Workflow Orchestration"],
)


@router.post("/claims/{claim_id}/preparation/run")
def run_preparation_stage(
    claim_id: UUID,
    request: PreparationRequest,
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
) -> dict:
    """Run one explicit A11–A15 stage from saved inputs; resume with returned references."""
    required = {"underpayment:execute"} if request.stage != "a11" else set()
    if request.stage == "a13":
        required.add("negotiation:floor")
    if not required.issubset(principal.permissions):
        raise HTTPException(status_code=403, detail="Required preparation permissions are missing.")

    row = db.execute(
        select(CanonicalClaim.normalized_claim, ClaimIntake.linked_dispute_id)
        .join(ClaimIntake, ClaimIntake.intake_id == CanonicalClaim.intake_id)
        .where(
            CanonicalClaim.canonical_claim_id == claim_id,
            CanonicalClaim.provider_organization_id == provider.organization_id,
            ClaimIntake.provider_organization_id == provider.organization_id,
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Canonical claim not found.")
    dispute_id = getattr(request.inputs, "dispute_id", None)
    if dispute_id is not None:
        if row.linked_dispute_id != dispute_id:
            raise HTTPException(status_code=409, detail="The preparation dispute does not match the workflow claim.")
        require_active_dispute_party(dispute_id=dispute_id, organization_id=provider.organization_id)

    try:
        result = build_provider_preidr_graph().invoke({
            "organization_id": provider.organization_id,
            "claim_id": claim_id,
            "actor_user_id": provider.user_id,
            "db_session": db,
            "canonical_claim": row.normalized_claim,
            "preparation_request": request,
        })
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return {"stage": request.stage, "result": result["preparation_result"]}


class WorkflowRunResponse(BaseModel):
    claim_id: UUID
    organization_id: UUID
    current_step: str
    is_claim_registered: bool
    ingested_documents_count: int = 0
    extracted_entities_count: int = 0
    readiness_status: str | None = None
    has_active_remittance: bool = False
    analysis_id: UUID | None = None
    analysis_version: int | None = None
    snapshot_hash: str | None = None
    underpayment_status: str | None = None
    underpayment_assessment_id: UUID | None = None
    underpayment_assessment_version: int | None = None
    potential_underpayment_amount: str | None = None
    deadline_analysis: dict | None = None
    batching_status: str | None = None
    batching_assessment_id: UUID | None = None
    unresolved_batch_claims: list[dict] = Field(default_factory=list)
    halt_reason: str | None = None
    errors: list[str] = Field(default_factory=list)


@router.post(
    "/claims/{claim_id}/run",
    response_model=WorkflowRunResponse,
    summary="Run connected agent workflow for a canonical claim",
)
def run_claim_workflow(
    claim_id: str,
    evidence_stage: str = Query("INITIATION"),
    dispute_id: UUID | None = Query(None),
    run_deadline_intelligence: bool = Query(False),
    run_claim_analysis: bool = Query(False),
    run_underpayment_detection: bool = Query(False),
    run_batching_intelligence: bool = Query(False),
    batch_claim_ids: list[UUID] | None = Query(None, max_length=99),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
    principal: AuthPrincipal = Depends(require_permission("claim:view")),
):
    """Execute the connected agent flow across A01 -> A08 -> A09 -> A10 -> Remittance -> A02 -> A03."""
    org_id = provider.organization_id
    if run_batching_intelligence and batch_claim_ids and "claim:import" not in principal.permissions:
        raise HTTPException(status_code=403, detail="Batch assessment permission is required.")
    if run_claim_analysis and (
        "analysis:execute" not in principal.permissions
        or not organization_membership_allows_a02(
            db, user_id=provider.user_id, provider_organization_id=org_id, action="analysis:execute"
        )
    ):
        raise HTTPException(status_code=403, detail="Claim analysis permission is required.")
    if run_underpayment_detection and (
        "underpayment:execute" not in principal.permissions
        or not organization_membership_allows_a03(
            db, user_id=provider.user_id, provider_organization_id=org_id, action="underpayment:execute"
        )
    ):
        raise HTTPException(status_code=403, detail="Underpayment assessment permission is required.")

    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    claim = db.scalar(select(CanonicalClaim).where(
        CanonicalClaim.canonical_claim_id == clean_claim_id,
        CanonicalClaim.provider_organization_id == org_id,
    ))
    if claim is None:
        raise HTTPException(status_code=404, detail="Canonical claim not found.")
    if dispute_id:
        require_active_dispute_party(dispute_id=dispute_id, organization_id=org_id)
    facts = resolve_workflow_events(db, clean_claim_id, dispute_id) if run_deadline_intelligence else {}
    graph = build_provider_preidr_graph()

    initial_state: ProviderPreIdrState = {
        "organization_id": org_id,
        "claim_id": clean_claim_id,
        "db_session": db,
        "actor_user_id": provider.user_id,
        "run_deadline_intelligence": run_deadline_intelligence,
        "run_claim_analysis": run_claim_analysis,
        "run_underpayment_detection": run_underpayment_detection,
        "run_batching_intelligence": run_batching_intelligence,
        "batching_claim_ids": [clean_claim_id, *batch_claim_ids] if batch_claim_ids else [],
        "is_claim_registered": True,
        "canonical_claim": claim.normalized_claim,
        **facts,
        "evidence_stage": evidence_stage,
        "input_files": [],
        "errors": [],
    }

    try:
        result = graph.invoke(initial_state)
        if result.get("underpayment_assessment_id") or result.get("batching_assessment_id"):
            db.commit()

        return WorkflowRunResponse(
            claim_id=clean_claim_id,
            organization_id=org_id,
            current_step=result.get("current_step", "unknown"),
            is_claim_registered=result.get("is_claim_registered", True),
            ingested_documents_count=len(result.get("ingested_documents", [])),
            extracted_entities_count=len(result.get("extracted_entities", [])),
            readiness_status=result.get("readiness_status"),
            has_active_remittance=result.get("has_active_remittance", False),
            analysis_id=result.get("analysis_id"),
            analysis_version=result.get("analysis_version"),
            snapshot_hash=result.get("snapshot_hash"),
            underpayment_status=result.get("underpayment_status"),
            underpayment_assessment_id=result.get("underpayment_assessment_id"),
            underpayment_assessment_version=result.get("underpayment_assessment_version"),
            potential_underpayment_amount=result.get("potential_underpayment_amount"),
            deadline_analysis=(result.get("deadline_analysis") or {
                "execution_status": "BLOCKED",
                "unresolved_reason": (
                    "A06 was not reached. Verify the receipt evidence and the workflow prerequisites."
                ),
            }) if run_deadline_intelligence else None,
            batching_status=result.get("batching_status", "UNRESOLVED") if run_batching_intelligence else None,
            batching_assessment_id=result.get("batching_assessment_id"),
            unresolved_batch_claims=result.get("unresolved_batch_claims", []),
            halt_reason=result.get("halt_reason"),
            errors=result.get("errors", []),
        )
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Workflow execution failed: {exc}",
        )
