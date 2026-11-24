"""FastAPI router for Agent A05: Federal IDR Eligibility Engine."""

from __future__ import annotations

import os
from collections.abc import Generator
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.agent import (
    FederalIdrEligibilityAgent,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.schemas import (
    A05EligibilityRequest,
    A05Output,
    CoverageType,
    NetworkStatus,
    SavedIdrEligibilityDetermination,
)

router = APIRouter(
    prefix="/federal-idr",
    tags=["Federal IDR Eligibility"],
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
def federal_idr_health():
    """Agent health probe and statutory rules version check."""
    return {
        "agent": "A05 Federal IDR Eligibility",
        "status": "healthy",
        "rule_version": "45CFR149_2026_V1",
        "federal_admin_fee": "15.00",
    }


@router.post("/evaluate", response_model=A05Output)
def evaluate_eligibility(
    request: A05EligibilityRequest,
    persist: bool = Query(True, description="Whether to persist determination record"),
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> A05Output:
    """Evaluate statutory eligibility under 45 CFR § 149 and persist determination."""
    agent = FederalIdrEligibilityAgent()
    if not request.organization_id:
        request.organization_id = org_id
    try:
        return agent.evaluate(request, db=db, persist=persist)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Federal IDR eligibility evaluation failed: {exc}",
        ) from exc


@router.post("/claims/{claim_id}", response_model=A05Output)
def evaluate_claim_eligibility(
    claim_id: UUID,
    payload: Optional[A05EligibilityRequest] = None,
    persist: bool = Query(True, description="Whether to persist determination record"),
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> A05Output:
    """Evaluate statutory eligibility for a specific canonical claim and persist determination."""
    if payload is None:
        raise HTTPException(
            status_code=400,
            detail="A05 Eligibility request payload with coverage_type, network_status, and place_of_service is required.",
        )
    agent = FederalIdrEligibilityAgent()

    req = payload
    req.claim_id = claim_id
    if not req.organization_id:
        req.organization_id = org_id

    try:
        return agent.evaluate(req, db=db, persist=persist)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Claim eligibility evaluation failed: {exc}",
        ) from exc


@router.get("/claims/{claim_id}/determinations", response_model=List[SavedIdrEligibilityDetermination])
def list_claim_determinations(
    claim_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> List[SavedIdrEligibilityDetermination]:
    """Retrieve historical eligibility determinations for a claim with tenant isolation."""
    agent = FederalIdrEligibilityAgent()
    return agent.list_claim_determinations(organization_id=org_id, claim_id=claim_id, db=db, limit=limit)


@router.get("/claims/{claim_id}/latest", response_model=Optional[SavedIdrEligibilityDetermination])
def get_latest_claim_determination(
    claim_id: UUID,
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> Optional[SavedIdrEligibilityDetermination]:
    """Retrieve latest eligibility determination for a claim with tenant isolation."""
    agent = FederalIdrEligibilityAgent()
    latest = agent.get_latest_claim_determination(organization_id=org_id, claim_id=claim_id, db=db)
    if not latest:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No Federal IDR eligibility determination found for claim '{claim_id}'",
        )
    return latest


@router.get("/determinations/{determination_id}", response_model=SavedIdrEligibilityDetermination)
def get_determination_by_id(
    determination_id: UUID,
    org_id: UUID = Depends(_resolve_provider_context),
    db: Optional[Session] = Depends(get_optional_db),
) -> SavedIdrEligibilityDetermination:
    """Retrieve a specific Federal IDR eligibility determination by ID with strict tenant isolation."""
    agent = FederalIdrEligibilityAgent()
    det = agent.get_determination(organization_id=org_id, determination_id=determination_id, db=db)
    if not det:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Federal IDR determination '{determination_id}' not found for tenant",
        )
    return det
