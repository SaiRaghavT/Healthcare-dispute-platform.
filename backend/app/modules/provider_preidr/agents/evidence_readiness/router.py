"""FastAPI router for Agent A10: Evidence Readiness."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.app.modules.provider_preidr.agents.evidence_readiness.agent import (
    EvidenceReadinessAgent,
)
from backend.app.modules.provider_preidr.agents.evidence_readiness.schemas import (
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalError,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
    require_active_dispute_party,
)

router = APIRouter(
    prefix="/evidence-readiness",
    tags=["Evidence Readiness"],
)


@router.get("/health")
def evidence_readiness_health():
    return {
        "agent": "A10 Evidence Readiness",
        "status": "healthy",
    }


@router.post("/assess", response_model=EvidenceReadinessResponse)
def assess_evidence_readiness(
    request: EvidenceReadinessRequest,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Assess dispute evidence for an authenticated active dispute party."""
    require_active_dispute_party(
        dispute_id=request.dispute_id,
        organization_id=provider.organization_id,
    )
    agent = EvidenceReadinessAgent()
    try:
        return agent.assess_dispute(
            request=request,
            organization_id=provider.organization_id,
        )
    except EvidenceRetrievalError:
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve evidence for assessment.",
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Evidence readiness evaluation failed: {error}",
        )


@router.post(
    "/assess/claim/{claim_id}",
    response_model=EvidenceReadinessResponse,
)
def assess_claim_evidence_readiness(
    claim_id: str,
    provider: ProviderContext = Depends(get_provider_context),
    stage: EvidenceStage = Query(EvidenceStage.INITIATION),
    service_type: str | None = Query(None),
    include_optional: bool = Query(True),
):
    """Assess evidence for a canonical claim within the authenticated org scope."""
    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = EvidenceReadinessAgent()
    try:
        return agent.assess_claim(
            claim_id=clean_claim_id,
            organization_id=provider.organization_id,
            stage=stage,
            service_type=service_type,
            include_optional=include_optional,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Claim evidence readiness evaluation failed: {error}",
        )

