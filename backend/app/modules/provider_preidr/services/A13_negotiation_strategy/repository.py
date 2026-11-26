"""Append A13 versions and read their separately scoped projections."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a13_negotiation_strategy.schemas import (
    ConfidentialStrategyTerms, NegotiationStrategy,
)
from backend.app.modules.provider_preidr.models.negotiation_strategy import NegotiationStrategyRecord


def _summary(record: NegotiationStrategyRecord) -> NegotiationStrategy:
    return NegotiationStrategy(
        strategy_id=record.strategy_id, version=record.version,
        organization_id=record.organization_id, dispute_id=record.dispute_id,
        created_by=record.created_by, created_at=record.created_at, **record.summary,
    )


def get_strategy(
    db: Session, *, organization_id: UUID, strategy_id: UUID, version: int | None = None,
) -> NegotiationStrategy | None:
    record = NegotiationStrategyRecord
    query = select(record).where(record.organization_id == organization_id, record.strategy_id == strategy_id)
    if version is None:
        query = query.order_by(record.version.desc()).limit(1)
    else:
        query = query.where(record.version == version)
    row = db.scalars(query).one_or_none()
    return _summary(row) if row is not None else None


def get_confidential_terms(db: Session, strategy: NegotiationStrategy) -> ConfidentialStrategyTerms:
    record = NegotiationStrategyRecord
    terms = db.scalars(select(record.confidential_terms).where(
        record.organization_id == strategy.organization_id,
        record.strategy_id == strategy.strategy_id,
        record.version == strategy.version,
    )).one()
    return ConfidentialStrategyTerms(strategy_id=strategy.strategy_id, version=strategy.version, **terms)


def append_strategy(
    db: Session, *, organization_id: UUID, strategy_id: UUID, version: int,
    dispute_id: UUID, created_by: UUID, summary: dict, confidential_terms: dict,
) -> NegotiationStrategy | None:
    record = NegotiationStrategyRecord
    statement = insert(record).values(
        organization_id=organization_id, strategy_id=strategy_id, version=version,
        dispute_id=dispute_id, created_by=created_by, summary=summary, confidential_terms=confidential_terms,
    ).on_conflict_do_nothing(
        index_elements=[record.organization_id, record.strategy_id, record.version],
    ).returning(record)
    row = db.scalars(statement).one_or_none()
    return _summary(row) if row is not None else None
