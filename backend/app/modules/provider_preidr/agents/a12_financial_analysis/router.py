"""Authenticated endpoints for running A12 and reading its stored versions."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import require_permission
from backend.app.modules.provider_preidr.services.A12_financial_analysis.repository import (
    append_consolidation,
    get_consolidation,
)
from backend.app.modules.provider_preidr.services.A12_financial_analysis.service import check_consolidation_freshness
from backend.app.modules.provider_preidr.services.provider_context import ProviderContext, get_provider_context

from .schemas import (
    FinancialConsolidationFreshness,
    FinancialConsolidationRequest,
    FinancialConsolidationRevisionRequest,
    SavedFinancialConsolidation,
)
from .service import FinancialConsolidationBlocked, consolidate_financials


router = APIRouter(prefix="/financial-analysis", tags=["Financial Analysis"])
Provider = Annotated[ProviderContext, Depends(get_provider_context)]
Database = Annotated[Session, Depends(get_db)]
CanRun = Depends(require_permission("underpayment:execute"))
CanRead = Depends(require_permission("underpayment:view"))


def _run(
    db: Session, request: FinancialConsolidationRequest, provider: ProviderContext,
    consolidation_id: UUID, version: int,
) -> SavedFinancialConsolidation:
    try:
        result = consolidate_financials(
            db, request=request, authorized_organization_id=provider.organization_id,
        )
    except FinancialConsolidationBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    saved = append_consolidation(
        db, organization_id=provider.organization_id, consolidation_id=consolidation_id,
        version=version, created_by=provider.user_id, result=result,
    )
    if saved is None:
        raise HTTPException(status_code=409, detail="A newer consolidation version already exists.")
    db.commit()
    return saved


@router.post("/runs", status_code=201, dependencies=[CanRun])
def create_run(
    request: FinancialConsolidationRequest, provider: Provider, db: Database,
) -> SavedFinancialConsolidation:
    return _run(db, request, provider, uuid4(), 1)


@router.post("/runs/{consolidation_id}/versions", status_code=201, dependencies=[CanRun])
def create_version(
    consolidation_id: UUID, request: FinancialConsolidationRevisionRequest,
    provider: Provider, db: Database,
) -> SavedFinancialConsolidation:
    current = get_consolidation(db, organization_id=provider.organization_id, consolidation_id=consolidation_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Financial consolidation not found.")
    if current.version != request.expected_version:
        raise HTTPException(status_code=409, detail="A newer consolidation version already exists.")
    return _run(db, request, provider, consolidation_id, current.version + 1)


@router.get("/runs/{consolidation_id}/versions/{version}", dependencies=[CanRead])
def read_version(
    consolidation_id: UUID, version: Annotated[int, Path(ge=1)],
    provider: Provider, db: Database,
) -> SavedFinancialConsolidation:
    """Read the exact historical result version for the selected organization."""
    saved = get_consolidation(
        db, organization_id=provider.organization_id, consolidation_id=consolidation_id, version=version,
    )
    if saved is None:
        raise HTTPException(status_code=404, detail="Financial consolidation version not found.")
    return saved


@router.get("/runs/{consolidation_id}/versions/{version}/freshness", dependencies=[CanRead])
def read_version_freshness(
    consolidation_id: UUID, version: Annotated[int, Path(ge=1)],
    provider: Provider, db: Database,
) -> FinancialConsolidationFreshness:
    saved = read_version(consolidation_id, version, provider, db)
    return check_consolidation_freshness(
        db, saved=saved, authorized_organization_id=provider.organization_id,
    )
