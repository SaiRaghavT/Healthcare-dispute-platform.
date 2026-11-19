
from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.modules.provider_preidr.models.analysis import (
    ClaimAnalysis,
)

from backend.app.modules.provider_preidr.schemas.underpayment import (
    A02AnalysisSnapshot,
)


class A02AnalysisSnapshotRetrievalError(Exception):
    """Raised when a persisted A02 analysis cannot be safely converted."""


def get_a02_analysis_snapshot(
    db: Session,
    *,
    analysis_id: UUID,
) -> A02AnalysisSnapshot | None:
    """
    Retrieve an exact persisted A02 analysis for A03.

    This function is read-only.

    It does not:
    - Recalculate A02 financial values.
    - Reconstruct source snapshots from live claim records.
    - Re-query current remittance records.
    - Modify or commit database records.

    Returns:
        A02AnalysisSnapshot when found.
        None when the requested analysis does not exist.

    Raises:
        ValueError: Invalid analysis ID.
        A02AnalysisSnapshotRetrievalError: Invalid persisted snapshot.
    """

    if not isinstance(analysis_id, UUID):
        raise ValueError("analysis_id must be a UUID.")

    statement = (
        select(ClaimAnalysis)
        .options(
            selectinload(ClaimAnalysis.lines),
        )
        .where(
            ClaimAnalysis.analysis_id == analysis_id,
        )
    )

    analysis_row = db.scalars(statement).one_or_none()

    if analysis_row is None:
        return None

    # Preserve the exact persisted A02 source snapshot.
    # Never rebuild it from mutable claim or remittance tables.
    snapshot_data = {
        "analysis_id": analysis_row.analysis_id,
        "analysis_version": analysis_row.analysis_version,
        "is_latest": analysis_row.is_latest,
        "analysis_status": analysis_row.analysis_status,

        "source_snapshot": analysis_row.source_snapshot,
        "source_snapshot_canonical": (
            analysis_row.source_snapshot_canonical
        ),
        "source_snapshot_hash": analysis_row.source_snapshot_hash,

        "currency": analysis_row.currency,
        "currency_consistent": analysis_row.currency_consistent,

        "header_billed_amount": analysis_row.header_billed_amount,
        "header_allowed_amount": analysis_row.header_allowed_amount,
        "header_paid_amount": analysis_row.header_paid_amount,

        "line_total_billed_amount": (
            analysis_row.line_total_billed_amount
        ),
        "line_total_allowed_amount": (
            analysis_row.line_total_allowed_amount
        ),
        "line_total_paid_amount": (
            analysis_row.line_total_paid_amount
        ),

        "effective_billed_amount": (
            analysis_row.effective_billed_amount
        ),
        "effective_billed_source": (
            analysis_row.effective_billed_source
        ),

        "effective_allowed_amount": (
            analysis_row.effective_allowed_amount
        ),
        "effective_allowed_source": (
            analysis_row.effective_allowed_source
        ),

        "effective_paid_amount": (
            analysis_row.effective_paid_amount
        ),
        "effective_paid_source": (
            analysis_row.effective_paid_source
        ),

        "total_disallowed_amount": (
            analysis_row.total_disallowed_amount
        ),
        "total_disputed_amount": (
            analysis_row.total_disputed_amount
        ),

        "payment_ratio_billed": (
            analysis_row.payment_ratio_billed
        ),
        "payment_ratio_allowed": (
            analysis_row.payment_ratio_allowed
        ),

        "data_completeness": analysis_row.data_completeness,
        "consistency_status": analysis_row.consistency_status,

        "remittance_status": analysis_row.remittance_status,
        "is_remittance_reconciled": (
            analysis_row.is_remittance_reconciled
        ),
        "remittance_total_adjustments": (
            analysis_row.remittance_total_adjustments
        ),
        "remittance_unreconciled_delta": (
            analysis_row.remittance_unreconciled_delta
        ),

        "analysis_details": analysis_row.analysis_details or {},
        "created_at": analysis_row.created_at,

        "lines": [
            {
                "line_analysis_id": line.line_analysis_id,
                "analysis_id": line.analysis_id,
                "line_number": line.line_number,
                "currency": line.currency,
                "billed_amount": line.billed_amount,
                "allowed_amount": line.allowed_amount,
                "paid_amount": line.paid_amount,
                "disallowed_amount": line.disallowed_amount,
                "disputed_amount": line.disputed_amount,
                "payment_ratio_billed": line.payment_ratio_billed,
                "payment_ratio_allowed": line.payment_ratio_allowed,
                "line_details": line.line_details or {},
            }
            for line in sorted(
                analysis_row.lines,
                key=lambda item: item.line_number,
            )
        ],
    }

    try:
        return A02AnalysisSnapshot.model_validate(snapshot_data)

    except Exception as exc:
        raise A02AnalysisSnapshotRetrievalError(
            "Persisted A02 analysis could not be validated "
            f"as an A03 snapshot. Analysis ID: {analysis_id}"
        ) from exc
