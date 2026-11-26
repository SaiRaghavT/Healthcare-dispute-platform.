"""Authenticated provider-only A13 strategy endpoints."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.human_auth import require_permission
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.repository import (
    append_strategy, get_confidential_terms, get_strategy,
)
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.service import NegotiationStrategyBlocked
from backend.app.modules.provider_preidr.services.A13_negotiation_strategy.strategy import build_strategy
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext, get_provider_context, require_active_dispute_party,
)

from .schemas import (
    ConfidentialStrategyTerms, CreateNegotiationStrategy, NegotiationStrategy, ReviseNegotiationStrategy,
)


router = APIRouter(prefix="/negotiation-strategy", tags=["Negotiation Strategy"])
Provider = Annotated[ProviderContext, Depends(get_provider_context)]
Database = Annotated[Session, Depends(get_db)]
Version = Annotated[int, Path(ge=1)]
CanRead = Depends(require_permission("underpayment:view"))
CanRun = Depends(require_permission("underpayment:execute"))
CanAccessFloor = Depends(require_permission("negotiation:floor"))


def _read(db: Session, provider: ProviderContext, strategy_id: UUID, version: int | None) -> NegotiationStrategy:
    strategy = get_strategy(db, organization_id=provider.organization_id, strategy_id=strategy_id, version=version)
    if strategy is None:
        raise HTTPException(status_code=404, detail="Negotiation strategy version not found.")
    require_active_dispute_party(dispute_id=strategy.dispute_id, organization_id=provider.organization_id)
    return strategy


def _create(
    db: Session, provider: ProviderContext, request: CreateNegotiationStrategy, strategy_id: UUID,
    previous: NegotiationStrategy | None = None,
) -> NegotiationStrategy:
    if previous is not None and request.dispute_id != previous.dispute_id:
        raise HTTPException(status_code=409, detail="A strategy revision must retain the original dispute.")
    require_active_dispute_party(dispute_id=request.dispute_id, organization_id=provider.organization_id)
    try:
        summary, terms = build_strategy(db, request=request, organization_id=provider.organization_id)
    except NegotiationStrategyBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if previous is not None and UUID(summary["claim_id"]) != previous.claim_id:
        raise HTTPException(status_code=409, detail="A strategy revision must retain the original claim.")
    saved = append_strategy(
        db, organization_id=provider.organization_id, strategy_id=strategy_id,
        version=previous.version + 1 if previous else 1, dispute_id=request.dispute_id,
        created_by=provider.user_id, summary=summary, confidential_terms=terms,
    )
    if saved is None:
        raise HTTPException(status_code=409, detail="A newer strategy version already exists.")
    db.commit()
    return saved


@router.post("/runs", status_code=201, dependencies=[CanRun, CanAccessFloor])
def create_run(request: CreateNegotiationStrategy, provider: Provider, db: Database) -> NegotiationStrategy:
    return _create(db, provider, request, uuid4())


@router.post("/runs/{strategy_id}/versions", status_code=201, dependencies=[CanRun, CanAccessFloor])
def create_version(
    strategy_id: UUID, request: ReviseNegotiationStrategy, provider: Provider, db: Database,
) -> NegotiationStrategy:
    previous = _read(db, provider, strategy_id, None)
    if previous.version != request.expected_version:
        raise HTTPException(status_code=409, detail="A newer strategy version already exists.")
    return _create(db, provider, request, strategy_id, previous)


@router.get("/runs/{strategy_id}/versions/{version}", dependencies=[CanRead])
def read_version(strategy_id: UUID, version: Version, provider: Provider, db: Database) -> NegotiationStrategy:
    return _read(db, provider, strategy_id, version)


@router.get("/runs/{strategy_id}/versions/{version}/confidential", dependencies=[CanRead, CanAccessFloor])
def read_confidential(
    strategy_id: UUID, version: Version, provider: Provider, db: Database, response: Response,
) -> ConfidentialStrategyTerms:
    response.headers["Cache-Control"] = "no-store"
    return get_confidential_terms(db, _read(db, provider, strategy_id, version))
