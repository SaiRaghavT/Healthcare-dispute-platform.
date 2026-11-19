"""FastAPI router for Agent A05: Federal IDR Eligibility Engine."""

from __future__ import annotations

import os
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.agent import (
    FederalIdrEligibilityAgent,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.schemas import (
    A05EligibilityRequest,
    A05Output,
    CoverageType,
    NetworkStatus,
)

router = APIRouter(
    prefix="/federal-idr",
    tags=["Federal IDR Eligibility"],
)


def _resolve_provider_context() -> UUID:
    """Resolve provider organization ID from environment."""
    org_str = os.getenv("DEV_PROVIDER_ORGANIZATION_ID", "11111111-1111-4111-8111-111111111111")
    try:
        return UUID(org_str.strip())
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=500,
            detail="Configured provider organization ID is invalid.",
        )


@router.get("/health")
def federal_idr_health():
    """Agent health probe and statutory rules version check."""
    return {
        "agent": "A05 Federal IDR Eligibility",
        "status": "healthy",
        "rule_version": "45CFR149_2026_V1",
        "federal_admin_fee": "15.00",
    }


@router.post("/evaluate", response_model=A05Output)
def evaluate_eligibility(request: A05EligibilityRequest) -> A05Output:
    """Evaluate statutory eligibility under 45 CFR § 149."""
    agent = FederalIdrEligibilityAgent()
    try:
        return agent.evaluate(request)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Federal IDR eligibility evaluation failed: {exc}",
        ) from exc


@router.post("/claims/{claim_id}", response_model=A05Output)
def evaluate_claim_eligibility(
    claim_id: UUID,
    payload: Optional[A05EligibilityRequest] = None,
) -> A05Output:
    """Evaluate statutory eligibility for a specific canonical claim."""
    agent = FederalIdrEligibilityAgent()
    org_id = _resolve_provider_context()

    req = payload or A05EligibilityRequest(
        claim_id=claim_id,
        organization_id=org_id,
        coverage_type=CoverageType.COMMERCIAL_SELF_INSURED,
        network_status=NetworkStatus.OUT_OF_NETWORK,
        place_of_service="23",
    )
    req.claim_id = claim_id
    if not req.organization_id:
        req.organization_id = org_id

    try:
        return agent.evaluate(req)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Claim eligibility evaluation failed: {exc}",
        ) from exc
