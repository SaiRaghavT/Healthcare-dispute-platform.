from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


class DisputeClaimLineRepository:
    """Read canonical claim lines already associated with a dispute."""

    def __init__(self, db: Session):
        self.db = db

    def find_for_dispute(self, dispute_id: UUID) -> list[dict]:
        rows = self.db.execute(
            text(
                """
                SELECT
                    line.line_item_id,
                    line.dispute_claim_id,
                    line.line_number,
                    line.service_code_system,
                    line.service_code,
                    line.service_description,
                    line.service_date,
                    line.place_of_service,
                    line.units,
                    line.currency
                FROM public.dispute_line_item AS line
                JOIN public.dispute_claim AS claim
                  ON claim.dispute_claim_id = line.dispute_claim_id
                 AND claim.dispute_id = line.dispute_id
                WHERE line.dispute_id = :dispute_id
                  AND claim.dispute_id = :dispute_id
                ORDER BY claim.dispute_claim_id, line.line_number
                """
            ),
            {"dispute_id": dispute_id},
        ).mappings().all()
        return [dict(row) for row in rows]
