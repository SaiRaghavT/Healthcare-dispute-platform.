"""FastAPI router for Agent A05: Federal IDR Eligibility Engine."""

from __future__ import annotations

import os
from collections.abc import Generator
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from backend.app.core.database import get_db
from backend.app.core.human_auth import AuthPrincipal, require_permission
from backend.app.modules.provider_preidr.models import CanonicalClaim
from backend.app.modules.provider_preidr.services.auth_audit.organization_membership_authorization import (
    organization_membership_allows_a02,
)
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context
from backend.app.modules.provider_preidr.services.A08_document_processing.repository import DocumentRepository
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.eligibility_repository import IdrEligibilityRepository
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.statutory_rules import HOSPITAL_OR_ASC_FACILITY_POS

from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.agent import (
    FederalIdrEligibilityAgent,
)
from backend.app.modules.provider_preidr.agents.a05_federal_idr_eligibility.schemas import (
    A05EligibilityRequest,
    A05Output,
    CoverageType,
    NetworkStatus,
    ReviewedA05EligibilityRequest,
    SavedIdrEligibilityDetermination,
)

router = APIRouter(
    prefix="/federal-idr",
    tags=["Federal IDR Eligibility"],
)


class ReviewedClaimFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    coverage_type: CoverageType
    network_status: NetworkStatus
    place_of_service: str = Field(pattern=r"^[0-9]{2}$")
    facility_network_status: NetworkStatus | None = None
    state_of_service: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    notice_and_consent_given: bool | None = None
    provider_specialty: str | None = Field(default=None, max_length=100)
    source_reference: str | None = Field(default=None, min_length=1, max_length=256)
    source_document_id: UUID | None = None
    source_document_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _owned_registered_claim(db: Session, claim_id: UUID, organization_id: UUID, *, lock: bool = False) -> CanonicalClaim:
    statement = select(CanonicalClaim).where(
        CanonicalClaim.canonical_claim_id == claim_id,
        CanonicalClaim.provider_organization_id == organization_id,
    )
    claim = db.scalar(statement.with_for_update() if lock else statement)
    if claim is None:
        raise HTTPException(status_code=404, detail="Registered claim not found.")
    return claim


@router.get("/canonical-claims/{claim_id}/latest", response_model=Optional[SavedIdrEligibilityDetermination])
def get_workspace_eligibility(
    claim_id: UUID,
    _principal: AuthPrincipal = Depends(require_permission("claim:view")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    _owned_registered_claim(db, claim_id, provider.organization_id)
    return IdrEligibilityRepository().get_latest_for_claim(provider.organization_id, claim_id, db=db)


@router.post("/canonical-claims/{claim_id}", response_model=SavedIdrEligibilityDetermination)
def assess_workspace_eligibility(
    claim_id: UUID,
    facts: ReviewedClaimFacts,
    principal: AuthPrincipal = Depends(require_permission("analysis:execute")),
    provider: ProviderContext = Depends(get_provider_context),
    db: Session = Depends(get_db),
):
    claim = _owned_registered_claim(db, claim_id, provider.organization_id, lock=True)
    if not organization_membership_allows_a02(
        db, user_id=principal.user_id, provider_organization_id=provider.organization_id, action="analysis:execute",
    ):
        raise HTTPException(status_code=403, detail="Claim analysis access is required for this provider organization.")
    facility = facts.place_of_service in HOSPITAL_OR_ASC_FACILITY_POS
    if facts.coverage_type == CoverageType.OTHER:
        raise HTTPException(status_code=422, detail="Confirm the coverage type before checking eligibility.")
    if facts.coverage_type == CoverageType.COMMERCIAL_FULLY_INSURED and not facts.state_of_service:
        raise HTTPException(status_code=422, detail="Confirm the state of service for fully insured coverage.")
    if facility and not facts.facility_network_status:
        raise HTTPException(status_code=422, detail="Confirm the facility's network status before checking eligibility.")
    needs_consent = (
        facility
        and facts.network_status == NetworkStatus.OUT_OF_NETWORK
        and facts.facility_network_status == NetworkStatus.IN_NETWORK
    )
    if needs_consent and facts.notice_and_consent_given is None:
        raise HTTPException(status_code=422, detail="Confirm whether notice and consent was signed.")
    if needs_consent and facts.notice_and_consent_given and not facts.provider_specialty:
        raise HTTPException(status_code=422, detail="Confirm the provider specialty when notice and consent was signed.")

    canonical = claim.normalized_claim
    service_lines = canonical.get("lines", [])
    known_places = {line["place_of_service"] for line in service_lines if line.get("place_of_service")}
    if known_places and known_places != {facts.place_of_service}:
        raise HTTPException(status_code=422, detail="The entered place of service conflicts with the saved service lines.")
    source_reference = facts.source_reference
    document_sha256 = None
    if facts.source_document_id:
        documents = DocumentRepository().find_by_claim_id(str(claim_id), str(provider.organization_id))
        document = next(
            (record for record in documents if str(record["document_id"]) == str(facts.source_document_id)),
            None,
        )
        if not document or not facts.source_document_sha256 or document.get("content_sha256") != facts.source_document_sha256:
            raise HTTPException(status_code=422, detail="Reload saved results and select a current document linked to this claim.")
        source_reference = document["document_name"]
        document_sha256 = document["content_sha256"]
    if not source_reference:
        raise HTTPException(status_code=422, detail="Select a claim document or enter an external evidence reference.")
    request = ReviewedA05EligibilityRequest(
        **facts.model_dump(exclude={"source_reference", "source_document_id", "source_document_sha256"}, mode="json"),
        claim_id=claim_id, organization_id=provider.organization_id,
        procedure_codes=list(dict.fromkeys(line["service_code"] for line in service_lines if line.get("service_code"))),
        date_of_service=canonical.get("date_of_service"),
        reviewed_source_reference=source_reference,
        source_document_id=facts.source_document_id,
        source_document_sha256=document_sha256,
        reviewer_id=principal.user_id,
    )
    result = FederalIdrEligibilityAgent().evaluate(request)
    result = result.model_copy(update={
        "claim_version": claim.registration_version,
        "evaluated_facts": {
            **result.evaluated_facts, "reviewer_id": str(principal.user_id), "source_reference": source_reference,
            **({
                "source_document_id": str(facts.source_document_id),
                "source_document_sha256": document_sha256,
            } if facts.source_document_id else {}),
        },
    })
    return IdrEligibilityRepository().save_determination(request, result, db=db, require_database=True)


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
