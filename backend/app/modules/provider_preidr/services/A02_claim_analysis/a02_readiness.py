"""Fail-closed canonical A02 readiness shared by execution and claim listing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_canonical_remittance_claim_ids,
)


@dataclass(frozen=True, slots=True)
class CanonicalA02Readiness:
    eligible: bool
    reason: str | None
    remittance_status: str


def evaluate_canonical_a02_readiness(
    *,
    row: dict[str, Any],
    accepted_remittance: bool,
) -> CanonicalA02Readiness:
    """Apply the canonical execution gate to one already loaded claim row.

    The repository's dispute_case reference exposes provider ownership but no
    lifecycle-state contract. This gate therefore requires an existing
    provider-owned session and does not infer which external states are active.
    """
    if not row.get("claim_exists"):
        return CanonicalA02Readiness(False, "Canonical claim was not found.", "NO_CLAIM")
    if int(row.get("line_count") or 0) == 0:
        return CanonicalA02Readiness(False, "Canonical claim has no service lines.", "NO_LINES")
    if not row.get("provider_session_valid"):
        return CanonicalA02Readiness(
            False,
            "Canonical claim is not linked to a provider-owned dispute session.",
            "NO_PROVIDER_SESSION",
        )
    if not accepted_remittance:
        return CanonicalA02Readiness(
            False,
            "Canonical claim has no accepted, provenance-verified remittance evidence.",
            "MISSING_ACCEPTED_REMITTANCE",
        )
    return CanonicalA02Readiness(True, None, "ACCEPTED")


def load_canonical_a02_readiness(
    db: Session,
    dispute_claim_ids: Iterable[UUID],
) -> dict[UUID, CanonicalA02Readiness]:
    """Load ownership, exact A01 provenance, and accepted remittance in batches.

    This uses a bounded number of queries for a claim list rather than issuing
    per-claim approval and remittance queries. A missing approval table or any
    query failure is a negative readiness result, never an approval signal.
    """
    claim_ids = tuple(dict.fromkeys(dispute_claim_ids))
    if not claim_ids:
        return {}

    try:
        statement = text(
            """
            SELECT
                c.dispute_claim_id,
                COUNT(DISTINCT dli.line_item_id) AS line_count,
                (
                    dc.dispute_id IS NOT NULL
                    AND dc.dispute_id = c.dispute_id
                    AND dc.workflow_side = 'PROVIDER'
                    AND dc.organization_type = 'PROVIDER'
                    AND owner.organization_type = 'PROVIDER'
                ) AS provider_session_valid,
                (
                    SELECT COUNT(*)
                    FROM public.claim_intake ci
                    WHERE ci.linked_dispute_claim_id = c.dispute_claim_id
                ) AS linked_intake_count
            FROM public.dispute_claim c
            LEFT JOIN public.dispute_case dc ON dc.dispute_id = c.dispute_id
            LEFT JOIN public.organization owner ON owner.organization_id = dc.organization_id
            LEFT JOIN public.dispute_line_item dli
              ON dli.dispute_claim_id = c.dispute_claim_id
             AND dli.dispute_id = c.dispute_id
            WHERE c.dispute_claim_id IN :claim_ids
            GROUP BY c.dispute_claim_id, c.dispute_id, dc.dispute_id,
                     dc.workflow_side, dc.organization_type, dc.organization_id,
                     owner.organization_type
            """
        ).bindparams(bindparam("claim_ids", expanding=True))
        rows = db.execute(statement, {"claim_ids": claim_ids}).mappings().all()
        by_id = {row["dispute_claim_id"]: dict(row, claim_exists=True) for row in rows}

        accepted_ids = accepted_canonical_remittance_claim_ids(db, claim_ids)
    except Exception:
        db.rollback()
        return {
            claim_id: CanonicalA02Readiness(
                False,
                "A02 readiness evidence could not be verified.",
                "UNVERIFIED",
            )
            for claim_id in claim_ids
        }

    results: dict[UUID, CanonicalA02Readiness] = {}
    for claim_id in claim_ids:
        row = by_id.get(claim_id, {"claim_exists": False})
        results[claim_id] = evaluate_canonical_a02_readiness(
            row=row,
            accepted_remittance=claim_id in accepted_ids,
        )
    return results
