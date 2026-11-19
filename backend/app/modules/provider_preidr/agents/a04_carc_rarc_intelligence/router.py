"""FastAPI router for Agent A04: CARC/RARC Intelligence."""

from __future__ import annotations

import os
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.agent import (
    CarcRarcIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    A04Output,
    CarcRarcInterpretationRequest,
)

router = APIRouter(
    prefix="/carc-rarc",
    tags=["CARC/RARC Intelligence"],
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
def carc_rarc_health():
    """Agent health and readiness probe."""
    agent = CarcRarcIntelligenceAgent()
    return {
        "agent": "A04 CARC/RARC Intelligence",
        "status": "healthy",
        "llm_available": agent.rebuttal_service.is_available(),
    }


@router.post("/interpret", response_model=A04Output)
def interpret_codes(request: CarcRarcInterpretationRequest) -> A04Output:
    """Interpret CARC and RARC codes with clinical rebuttal generation."""
    agent = CarcRarcIntelligenceAgent()
    try:
        return agent.interpret(request)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"CARC/RARC interpretation failed: {exc}",
        ) from exc


@router.post("/claims/{claim_id}", response_model=A04Output)
def interpret_claim_codes(claim_id: UUID, payload: Optional[CarcRarcInterpretationRequest] = None) -> A04Output:
    """Interpret codes for a specific canonical claim."""
    agent = CarcRarcIntelligenceAgent()
    org_id = _resolve_provider_context()

    req = payload or CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
    )
    req.claim_id = claim_id
    if not req.organization_id:
        req.organization_id = org_id

    try:
        return agent.interpret(req)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Claim CARC/RARC interpretation failed: {exc}",
        ) from exc
