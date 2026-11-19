"""FastAPI router for Provider Pre-IDR Agent Workflow Orchestration."""

from __future__ import annotations

import os
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.app.modules.provider_preidr.graph.state import ProviderPreIdrState
from backend.app.modules.provider_preidr.graph.workflow import (
    build_provider_preidr_graph,
)

router = APIRouter(
    prefix="/workflow",
    tags=["Workflow Orchestration"],
)


def _resolve_provider_context() -> UUID:
    org_str = os.getenv("DEV_PROVIDER_ORGANIZATION_ID", "11111111-1111-4111-8111-111111111111")
    try:
        return UUID(org_str.strip())
    except (ValueError, TypeError) as error:
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is invalid.",
        ) from error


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
):
    """Execute the connected agent flow across A01 -> A08 -> A09 -> A10 -> Remittance -> A02 -> A03."""
    org_id = _resolve_provider_context()

    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    graph = build_provider_preidr_graph()

    initial_state: ProviderPreIdrState = {
        "organization_id": org_id,
        "claim_id": clean_claim_id,
        "is_claim_registered": True,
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
            halt_reason=result.get("halt_reason"),
            errors=result.get("errors", []),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Workflow execution failed: {exc}",
        )
