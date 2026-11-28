"""Store and retrieve exact versions of A14 cohort snapshots."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.agents.a14_payer_intelligence.schemas import (
    PayerCohortProfile,
    PayerCohortRequest,
    SavedPayerProfile,
)
from backend.app.modules.provider_preidr.models.payer_intelligence import PayerIntelligenceProfileRecord


def _saved(row: PayerIntelligenceProfileRecord) -> SavedPayerProfile:
    return SavedPayerProfile(
        profile_id=row.profile_id, version=row.version,
        created_by=row.created_by, created_at=row.created_at, **row.snapshot,
    )


def get_profile(
    db: Session, *, organization_id: UUID, profile_id: UUID, version: int | None = None,
) -> SavedPayerProfile | None:
    record = PayerIntelligenceProfileRecord
    query = select(record).where(record.organization_id == organization_id, record.profile_id == profile_id)
    if version is None:
        query = query.order_by(record.version.desc()).limit(1)
    else:
        query = query.where(record.version == version)
    row = db.scalars(query).one_or_none()
    return _saved(row) if row is not None else None


def append_profile(
    db: Session, *, organization_id: UUID, profile_id: UUID, version: int, created_by: UUID,
    cohort: PayerCohortRequest, result: PayerCohortProfile,
) -> SavedPayerProfile | None:
    if result.organization_id != organization_id or result.payer_organization_id != cohort.payer_organization_id:
        raise ValueError("The A14 result does not match the authorized cohort.")
    record = PayerIntelligenceProfileRecord
    statement = insert(record).values(
        organization_id=organization_id,
        profile_id=profile_id,
        version=version,
        payer_organization_id=cohort.payer_organization_id,
        created_by=created_by,
        snapshot={
            "schema_version": "1.0",
            "cohort": cohort.model_dump(mode="json"),
            "result": result.model_dump(mode="json"),
        },
    ).on_conflict_do_nothing(
        index_elements=[record.organization_id, record.profile_id, record.version],
    ).returning(record)
    row = db.scalars(statement).one_or_none()
    return _saved(row) if row is not None else None
