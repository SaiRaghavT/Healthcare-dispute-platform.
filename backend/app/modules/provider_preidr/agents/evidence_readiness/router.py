
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.app.modules.provider_preidr.agents.evidence_readiness.schemas import (
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
)

from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_service import (
    EvidenceReadinessService,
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


@router.post(
    "/assess",
    response_model=EvidenceReadinessResponse,
)
def assess_evidence_readiness(
    request: EvidenceReadinessRequest,
    provider: ProviderContext = Depends(get_provider_context),
):
    require_active_dispute_party(
        dispute_id=request.dispute_id,
        organization_id=provider.organization_id,
    )

    service = EvidenceReadinessService()

    try:
        result = service.assess_dispute(
            request=request,
            organization_id=provider.organization_id,
        )

        return result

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

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Evidence readiness assessment failed.",
        )
