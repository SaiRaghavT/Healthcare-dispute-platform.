"""FastAPI router for Agent A04: CARC/RARC Intelligence."""

from __future__ import annotations

import os
from collections.abc import Generator
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.agent import (
    CarcRarcIntelligenceAgent,
)
from backend.app.modules.provider_preidr.agents.a04_carc_rarc_intelligence.schemas import (
    A04Output,
    CarcRarcInterpretationRequest,
    SavedCarcRarcAssessment,
)

router = APIRouter(
    prefix="/carc-rarc",
    tags=["CARC/RARC Intelligence"],
)


def get_optional_db() -> Generator[Optional[Session], None, None]:
    """Yield a database session if accessible, otherwise None for in-memory operation."""
    session = None
    try:
        from backend.app.core.database import get_session_factory
        session = get_session_factory()()
        session.execute(text("SELECT 1"))
    except Exception:
        if session:
            try:
                session.close()
            except Exception:
                pass
        session = None

    try:
        yield session
    finally:
        if session:
            try:
                session.close()
            except Exception:
                pass


def _resolve_provider_context(
    x_organization_id: Optional[str] = Header(None, alias="X-Organization-ID"),
) -> UUID:
    """Resolve provider organization ID from header or environment."""
    if x_organization_id and x_organization_id.strip():
        try:
            return UUID(x_organization_id.strip())
        except (ValueError, TypeError):
            pass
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
def interpret_codes(
    request: CarcRarcInterpretationRequest,
    persist: bool = Query(True, description="Whether to persist assessment record"),
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> A04Output:
    """Interpret CARC and RARC codes with clinical rebuttal generation and persistence."""
    agent = CarcRarcIntelligenceAgent()
    if not request.organization_id:
        request.organization_id = org_id
    try:
        return agent.interpret(request, db=db, persist=persist)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"CARC/RARC interpretation failed: {exc}",
        ) from exc


@router.post("/claims/{claim_id}", response_model=A04Output)
def interpret_claim_codes(
    claim_id: UUID,
    payload: Optional[CarcRarcInterpretationRequest] = None,
    persist: bool = Query(True, description="Whether to persist assessment record"),
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> A04Output:
    """Interpret codes for a specific canonical claim and persist assessment."""
    agent = CarcRarcIntelligenceAgent()

    req = payload or CarcRarcInterpretationRequest(
        claim_id=claim_id,
        organization_id=org_id,
    )
    req.claim_id = claim_id
    if not req.organization_id:
        req.organization_id = org_id

    try:
        return agent.interpret(req, db=db, persist=persist)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Claim CARC/RARC interpretation failed: {exc}",
        ) from exc


@router.get("/claims/{claim_id}/assessments", response_model=List[SavedCarcRarcAssessment])
def list_claim_assessments(
    claim_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> List[SavedCarcRarcAssessment]:
    """Retrieve historical assessments for a claim with tenant isolation."""
    agent = CarcRarcIntelligenceAgent()
    return agent.list_claim_assessments(organization_id=org_id, claim_id=claim_id, db=db, limit=limit)


@router.get("/claims/{claim_id}/latest", response_model=Optional[SavedCarcRarcAssessment])
def get_latest_claim_assessment(
    claim_id: UUID,
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> Optional[SavedCarcRarcAssessment]:
    """Retrieve latest assessment for a claim with tenant isolation."""
    agent = CarcRarcIntelligenceAgent()
    latest = agent.get_latest_claim_assessment(organization_id=org_id, claim_id=claim_id, db=db)
    if not latest:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No CARC/RARC assessment found for claim '{claim_id}'",
        )
    return latest


@router.get("/assessments/{assessment_id}", response_model=SavedCarcRarcAssessment)
def get_assessment_by_id(
    assessment_id: UUID,
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> SavedCarcRarcAssessment:
    """Retrieve a specific CARC/RARC assessment by ID with strict tenant isolation."""
    agent = CarcRarcIntelligenceAgent()
    ass = agent.get_assessment(organization_id=org_id, assessment_id=assessment_id, db=db)
    if not ass:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"CARC/RARC assessment '{assessment_id}' not found for tenant",
        )
    return ass
