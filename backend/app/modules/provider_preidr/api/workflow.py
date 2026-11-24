"""FastAPI router for Provider Pre-IDR Agent Workflow Orchestration."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.modules.provider_preidr.agents.a06_deadline_intelligence.assessment_repository import resolve_workflow_events
from backend.app.modules.provider_preidr.models.canonical_claim import CanonicalClaim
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
    potential_underpayment_amount: str | None = None
    deadline_analysis: dict | None = None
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
    run_underpayment_detection: bool = Query(False),
    run_batching_intelligence: bool = Query(False),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    """Execute the connected agent flow across A01 -> A08 -> A09 -> A10 -> Remittance -> A02 -> A03."""
    org_id = provider.organization_id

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
        "run_deadline_intelligence": run_deadline_intelligence,
        "run_underpayment_detection": run_underpayment_detection,
        "run_batching_intelligence": run_batching_intelligence,
        "is_claim_registered": True,
        "canonical_claim": claim.normalized_claim,
        **facts,
        "evidence_stage": evidence_stage,
        "input_files": [],
        "errors": [],
    }

    try:
        result = graph.invoke(initial_state)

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
            potential_underpayment_amount=result.get("potential_underpayment_amount"),
            deadline_analysis=(result.get("deadline_analysis") or {
                "execution_status": "BLOCKED",
                "unresolved_reason": (
                    "A06 was not reached. Verify the receipt evidence and the workflow prerequisites."
                ),
            }) if run_deadline_intelligence else None,
            halt_reason=result.get("halt_reason"),
            errors=result.get("errors", []),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Workflow execution failed: {exc}",
        )
