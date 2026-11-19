"""FastAPI router for Agent A10: Evidence Readiness."""

from __future__ import annotations

import os
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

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
from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_service import (
    EvidenceReadinessService,
)

router = APIRouter(
    prefix="/evidence-readiness",
    tags=["Evidence Readiness"],
)


def get_provider_organization_id() -> UUID:
    """Retrieve the configured development provider organization context."""
    organization_id = os.getenv("DEV_PROVIDER_ORGANIZATION_ID")

    if not organization_id or not organization_id.strip():
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is not configured.",
        )

    try:
        return UUID(organization_id.strip())
    except (ValueError, TypeError) as error:
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is invalid.",
        ) from error


def _resolve_provider_context() -> UUID:
    """Fallback resolver that uses default dev org if not set."""
    org_str = os.getenv("DEV_PROVIDER_ORGANIZATION_ID", "11111111-1111-4111-8111-111111111111")
    try:
        return UUID(org_str.strip())
    except (ValueError, TypeError) as error:
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is invalid.",
        ) from error


@router.get("/health")
def evidence_readiness_health():
    return {
        "agent": "A10 Evidence Readiness",
        "status": "healthy",
    }


@router.post(
    "/assess",
    response_model=EvidenceReadinessResponse,
)
def assess_evidence_readiness(
    request: EvidenceReadinessRequest,
):
    """Assess evidence readiness for a dispute case."""
    organization_id = get_provider_organization_id()
    service = EvidenceReadinessService()

    try:
        return service.assess_dispute(
            request=request,
            organization_id=organization_id,
        )
    except EvidenceRetrievalError:
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve evidence for assessment.",
        )
    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )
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
    stage: EvidenceStage = Query(EvidenceStage.INITIATION),
    service_type: str | None = Query(None),
    include_optional: bool = Query(True),
):
    """Assess evidence readiness directly for a canonical claim."""
    organization_id = _resolve_provider_context()

    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = EvidenceReadinessAgent()

    try:
        return agent.assess_claim(
            claim_id=clean_claim_id,
            organization_id=organization_id,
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
