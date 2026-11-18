
from __future__ import annotations

import os
from uuid import UUID

from fastapi import APIRouter, HTTPException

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


router = APIRouter(
    prefix="/evidence-readiness",
    tags=["Evidence Readiness"],
)


def get_provider_organization_id() -> UUID:
    """
    Retrieve the configured development provider organization.

    Production implementation must use authenticated organization
    context rather than a development environment variable.
    """

    organization_id = os.getenv("DEV_PROVIDER_ORGANIZATION_ID")

    if not organization_id or not organization_id.strip():
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is not configured.",
        )

    try:
        return UUID(organization_id.strip())
    except ValueError as error:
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
    organization_id = get_provider_organization_id()

    service = EvidenceReadinessService()

    try:
        result = service.assess_dispute(
            request=request,
            organization_id=organization_id,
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
