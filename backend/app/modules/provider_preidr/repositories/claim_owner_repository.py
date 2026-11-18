"""Read claim and A02 analysis ownership references for authorization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.models.analysis import ClaimAnalysis
from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
from backend.app.modules.provider_preidr.models.referenced_tables import metadata


organization_table = metadata.tables["public.organization"]


@dataclass(frozen=True, slots=True)
class StagedClaimOwnershipRecord:
    intake_id: UUID
    provider_organization_id: Any
    provider_organization_type: Any


@dataclass(frozen=True, slots=True)
class CanonicalClaimOwnershipRecord:
    dispute_claim_id: UUID
    claim_dispute_id: Any
    case_dispute_id: Any
    organization_id: Any
    workflow_side: Any
    organization_type: Any
    owner_organization_type: Any


@dataclass(frozen=True, slots=True)
class AnalysisSourceRecord:
    analysis_id: UUID
    intake_id: Any
    dispute_claim_id: Any
    dispute_id: Any


def find_staged_claim_ownership(
    db: Session, *, intake_id: UUID
) -> StagedClaimOwnershipRecord | None:
    """Read the staged provider reference and verify its directory type."""
    statement = (
        select(
            ClaimIntake.intake_id,
            ClaimIntake.provider_organization_id,
            organization_table.c.organization_type.label(
                "provider_organization_type"
            ),
        )
        .select_from(
            ClaimIntake.__table__.outerjoin(
                organization_table,
                organization_table.c.organization_id
                == ClaimIntake.provider_organization_id,
            )
        )
        .where(ClaimIntake.intake_id == intake_id)
    )
    row = db.execute(statement).mappings().one_or_none()
    if row is None:
        return None
    return StagedClaimOwnershipRecord(**dict(row))


def find_canonical_claim_ownership(
    db: Session, *, dispute_claim_id: UUID
) -> CanonicalClaimOwnershipRecord | None:
    """Read canonical claim and provider-dispute owner through its dispute."""
    statement = text(
        """
        SELECT
            c.dispute_claim_id,
            c.dispute_id AS claim_dispute_id,
            dc.dispute_id AS case_dispute_id,
            dc.organization_id,
            dc.workflow_side,
            dc.organization_type,
            owner.organization_type AS owner_organization_type
        FROM public.dispute_claim AS c
        LEFT JOIN public.dispute_case AS dc
          ON dc.dispute_id = c.dispute_id
        LEFT JOIN public.organization AS owner
          ON owner.organization_id = dc.organization_id
        WHERE c.dispute_claim_id = :dispute_claim_id
        """
    )
    row = (
        db.execute(statement, {"dispute_claim_id": dispute_claim_id})
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return CanonicalClaimOwnershipRecord(**dict(row))


def find_analysis_source(
    db: Session, *, analysis_id: UUID
) -> AnalysisSourceRecord | None:
    """Read only A02's persisted source foreign-key references."""
    statement = select(
        ClaimAnalysis.analysis_id,
        ClaimAnalysis.intake_id,
        ClaimAnalysis.dispute_claim_id,
        ClaimAnalysis.dispute_id,
    ).where(ClaimAnalysis.analysis_id == analysis_id)
    row = db.execute(statement).mappings().one_or_none()
    if row is None:
        return None
    return AnalysisSourceRecord(**dict(row))
