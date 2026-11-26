"""Read and append organization-scoped A12 result versions."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a12_financial_analysis.schemas import (
    FinancialConsolidationResult,
    SavedFinancialConsolidation,
)
from backend.app.modules.provider_preidr.models.financial_analysis import FinancialConsolidationRecord


def get_consolidation(
    db: Session, *, organization_id: UUID, consolidation_id: UUID, version: int | None = None,
) -> SavedFinancialConsolidation | None:
    record = FinancialConsolidationRecord
    query = select(record).where(
        record.organization_id == organization_id, record.consolidation_id == consolidation_id,
    )
    if version is not None:
        query = query.where(record.version == version)
    else:
        query = query.order_by(record.version.desc()).limit(1)
    row = db.scalars(query).one_or_none()
    return _saved_result(row) if row is not None else None


def append_consolidation(
    db: Session, *, organization_id: UUID, consolidation_id: UUID,
    version: int, created_by: UUID, result: FinancialConsolidationResult,
) -> SavedFinancialConsolidation | None:
    if result.organization_id != organization_id:
        raise ValueError("A12 result organization does not match the authorized organization.")
    record = FinancialConsolidationRecord
    query = (
        insert(record)
        .values(
            organization_id=organization_id,
            consolidation_id=consolidation_id,
            version=version,
            created_by=created_by,
            result={"schema_version": "1.0", "result": result.model_dump(mode="json")},
        )
        .on_conflict_do_nothing(index_elements=[record.organization_id, record.consolidation_id, record.version])
        .returning(record)
    )
    row = db.scalars(query).one_or_none()
    return _saved_result(row) if row is not None else None


def _saved_result(row: FinancialConsolidationRecord) -> SavedFinancialConsolidation:
    return SavedFinancialConsolidation(
        consolidation_id=row.consolidation_id,
        version=row.version,
        created_by=row.created_by,
        created_at=row.created_at,
        **row.result,
    )
