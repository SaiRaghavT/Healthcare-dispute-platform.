"""Authenticated endpoints for exact A14 payer profiles."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import require_permission
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.comparison import compare_profiles
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.methodology import METHODOLOGY
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.repository import append_profile, get_profile
from backend.app.modules.provider_preidr.services.A14_payer_intelligence.service import analyze_payer_cohort
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context

from .schemas import (
    ComparePayerProfiles, PayerCohortRequest, PayerMethodology, PayerProfileComparison,
    RevisePayerCohort, SavedPayerProfile,
)


router = APIRouter(prefix="/payer-intelligence", tags=["Payer Intelligence"])
Provider = Annotated[ProviderContext, Depends(get_provider_context)]
Database = Annotated[Session, Depends(get_db)]
CanRun = Depends(require_permission("underpayment:execute"))
CanRead = Depends(require_permission("underpayment:view"))


@router.get("/methodology", dependencies=[CanRead])
def read_methodology() -> PayerMethodology:
    return METHODOLOGY


def _save(
    db: Session, provider: ProviderContext, request: PayerCohortRequest, profile_id: UUID, version: int,
) -> SavedPayerProfile:
    result = analyze_payer_cohort(db, request=request, authorized_organization_id=provider.organization_id)
    if not result.in_scope_claim_count:
        raise HTTPException(status_code=409, detail="No claims match the payer, dates, and organization.")
    saved = append_profile(
        db, organization_id=provider.organization_id, profile_id=profile_id, version=version,
        created_by=provider.user_id, cohort=request, result=result,
    )
    if saved is None:
        raise HTTPException(status_code=409, detail="A newer payer profile version already exists.")
    db.commit()
    return saved


@router.post("/profiles", status_code=201, dependencies=[CanRun])
def create_profile(request: PayerCohortRequest, provider: Provider, db: Database) -> SavedPayerProfile:
    return _save(db, provider, request, uuid4(), 1)


@router.post("/profiles/{profile_id}/versions", status_code=201, dependencies=[CanRun])
def revise_profile(
    profile_id: UUID, request: RevisePayerCohort, provider: Provider, db: Database,
) -> SavedPayerProfile:
    current = get_profile(db, organization_id=provider.organization_id, profile_id=profile_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Payer profile not found.")
    if request.expected_version != current.version:
        raise HTTPException(status_code=409, detail="A newer payer profile version already exists.")
    if request.payer_organization_id != current.cohort.payer_organization_id:
        raise HTTPException(status_code=409, detail="A profile revision must retain the original payer.")
    cohort = PayerCohortRequest.model_validate(request.model_dump(exclude={"expected_version"}))
    return _save(db, provider, cohort, profile_id, current.version + 1)


@router.get("/profiles/{profile_id}/versions/{version}", dependencies=[CanRead])
def read_profile(
    profile_id: UUID, version: Annotated[int, Path(ge=1)], provider: Provider, db: Database,
) -> SavedPayerProfile:
    saved = get_profile(db, organization_id=provider.organization_id, profile_id=profile_id, version=version)
    if saved is None:
        raise HTTPException(status_code=404, detail="Payer profile version not found.")
    return saved


@router.post("/comparisons", dependencies=[CanRead])
def compare_saved_profiles(
    request: ComparePayerProfiles, provider: Provider, db: Database,
) -> PayerProfileComparison:
    baseline = read_profile(request.baseline.profile_id, request.baseline.version, provider, db)
    comparison = read_profile(request.comparison.profile_id, request.comparison.version, provider, db)
    try:
        return compare_profiles(baseline, comparison)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
