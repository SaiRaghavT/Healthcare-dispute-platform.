from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.base import Base

# ---------------------------------------------------------------------------
# ORM-level immutability helpers (defence-in-depth; DB triggers are primary)
# ---------------------------------------------------------------------------
_ANALYSIS_MUTABLE_COLUMNS: frozenset[str] = frozenset({"is_latest"})


def _raise_if_immutable_column_modified(mapper, connection, target) -> None:  # noqa: ANN001
    """Before-update event: allow only the controlled is_latest transition."""
    history = target.__class__.__mapper__.attrs
    for attr in history:
        if attr.key in _ANALYSIS_MUTABLE_COLUMNS:
            continue
        hist = getattr(target.__class__, attr.key).impl.get_history(target, None)
        if hist.deleted:
            raise ValueError(
                f"ClaimAnalysis record {target.analysis_id} is immutable. "
                f"Column '{attr.key}' cannot be modified after creation. "
                "Only the is_latest flag may be transitioned."
            )


def _raise_on_delete(mapper, connection, target) -> None:  # noqa: ANN001
    """Before-delete event: analysis records must never be deleted."""
    raise ValueError(
        f"ClaimAnalysis record {target.analysis_id} is immutable and cannot be deleted. "
        "Historical analysis records are preserved permanently."
    )


def _raise_on_line_update(mapper, connection, target) -> None:  # noqa: ANN001
    """Before-update event for ClaimLineAnalysis — no columns are mutable."""
    raise ValueError(
        f"ClaimLineAnalysis record {target.line_analysis_id} is immutable. "
        "Line analysis records cannot be modified after creation."
    )


def _raise_on_line_delete(mapper, connection, target) -> None:  # noqa: ANN001
    """Before-delete event for ClaimLineAnalysis."""
    raise ValueError(
        f"ClaimLineAnalysis record {target.line_analysis_id} is immutable and cannot be deleted."
    )


class ClaimAnalysis(Base):
    """Immutable claim-level financial, consistency, remittance, segmentation, and anomaly snapshot."""

    __tablename__ = "claim_analysis"
    __table_args__ = (
        ForeignKeyConstraint(
            ["dispute_claim_id", "dispute_id"],
            [
                "public.dispute_claim.dispute_claim_id",
                "public.dispute_claim.dispute_id",
            ],
            name="fk_claim_analysis_dispute_claim",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(intake_id IS NOT NULL AND dispute_claim_id IS NULL AND dispute_id IS NULL) "
            "OR (intake_id IS NULL AND dispute_claim_id IS NOT NULL AND dispute_id IS NOT NULL)",
            name="chk_claim_analysis_parent_exclusivity",
        ),
        CheckConstraint(
            "analysis_version IS NOT NULL AND analysis_version >= 1",
            name="chk_claim_analysis_version_positive",
        ),
        CheckConstraint(
            "analysis_status IS NOT NULL AND analysis_status IN ('COMPLETED', 'FAILED')",
            name="chk_claim_analysis_status",
        ),
        CheckConstraint(
            "(analysis_status IS NOT NULL AND analysis_status = 'FAILED') "
            "OR (analysis_status IS NOT NULL AND analysis_status = 'COMPLETED' "
            "AND data_completeness IS NOT NULL "
            "AND consistency_status IS NOT NULL "
            "AND remittance_status IS NOT NULL "
            "AND assigned_segment IS NOT NULL "
            "AND segmentation_confidence IS NOT NULL "
            "AND anomaly_severity IS NOT NULL "
            "AND detection_method IS NOT NULL "
            "AND (anomaly_severity = 'INSUFFICIENT_DATA' OR anomaly_score IS NOT NULL))",
            name="chk_claim_analysis_completed_fields",
        ),
        CheckConstraint(
            "currency IS NULL OR (currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="chk_claim_analysis_currency_format",
        ),
        CheckConstraint(
            "(currency_consistent = TRUE AND (consistency_status IS NULL OR consistency_status <> 'CURRENCY_MISMATCH')) "
            "OR (currency_consistent = FALSE "
            "AND currency IS NULL "
            "AND line_total_billed_amount IS NULL "
            "AND line_total_allowed_amount IS NULL "
            "AND line_total_paid_amount IS NULL "
            "AND effective_billed_amount IS NULL "
            "AND effective_billed_source = 'UNAVAILABLE' "
            "AND effective_allowed_amount IS NULL "
            "AND effective_allowed_source = 'UNAVAILABLE' "
            "AND effective_paid_amount IS NULL "
            "AND effective_paid_source = 'UNAVAILABLE' "
            "AND consistency_status IS NOT NULL "
            "AND consistency_status = 'CURRENCY_MISMATCH')",
            name="chk_claim_analysis_currency_mismatch_integrity",
        ),
        CheckConstraint(
            "(header_billed_amount IS NULL OR (header_billed_amount >= 0 AND header_billed_amount <> 'NaN'::numeric)) "
            "AND (header_allowed_amount IS NULL OR (header_allowed_amount >= 0 AND header_allowed_amount <> 'NaN'::numeric)) "
            "AND (header_paid_amount IS NULL OR header_paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
            "AND (line_total_billed_amount IS NULL OR (line_total_billed_amount >= 0 AND line_total_billed_amount <> 'NaN'::numeric)) "
            "AND (line_total_allowed_amount IS NULL OR (line_total_allowed_amount >= 0 AND line_total_allowed_amount <> 'NaN'::numeric)) "
            "AND (line_total_paid_amount IS NULL OR line_total_paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
            "AND (effective_billed_amount IS NULL OR (effective_billed_amount >= 0 AND effective_billed_amount <> 'NaN'::numeric)) "
            "AND (effective_allowed_amount IS NULL OR (effective_allowed_amount >= 0 AND effective_allowed_amount <> 'NaN'::numeric)) "
            "AND (effective_paid_amount IS NULL OR effective_paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
            "AND (total_disputed_amount IS NULL OR (total_disputed_amount >= 0 AND total_disputed_amount <> 'NaN'::numeric))",
            name="chk_claim_analysis_non_negative_amounts",
        ),
        CheckConstraint(
            "total_disallowed_amount IS NULL OR total_disallowed_amount <> 'NaN'::numeric",
            name="chk_claim_analysis_disallowed_amount_finite",
        ),
        CheckConstraint(
            "effective_billed_source IN ('HEADER', 'DERIVED_FROM_LINES', 'UNAVAILABLE') "
            "AND effective_allowed_source IN ('HEADER', 'DERIVED_FROM_LINES', 'UNAVAILABLE') "
            "AND effective_paid_source IN ('HEADER', 'DERIVED_FROM_LINES', 'UNAVAILABLE')",
            name="chk_claim_analysis_amount_sources",
        ),
        CheckConstraint(
            "((effective_billed_source = 'UNAVAILABLE' AND effective_billed_amount IS NULL) "
            "OR (effective_billed_source IN ('HEADER', 'DERIVED_FROM_LINES') AND effective_billed_amount IS NOT NULL)) "
            "AND ((effective_allowed_source = 'UNAVAILABLE' AND effective_allowed_amount IS NULL) "
            "OR (effective_allowed_source IN ('HEADER', 'DERIVED_FROM_LINES') AND effective_allowed_amount IS NOT NULL)) "
            "AND ((effective_paid_source = 'UNAVAILABLE' AND effective_paid_amount IS NULL) "
            "OR (effective_paid_source IN ('HEADER', 'DERIVED_FROM_LINES') AND effective_paid_amount IS NOT NULL))",
            name="chk_claim_analysis_effective_amount_integrity",
        ),
        CheckConstraint(
            "(payment_ratio_billed IS NULL OR payment_ratio_billed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
            "AND (payment_ratio_allowed IS NULL OR payment_ratio_allowed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric))",
            name="chk_claim_analysis_ratios",
        ),
        CheckConstraint(
            "data_completeness IS NULL OR data_completeness IN ('COMPLETE', 'PARTIAL_DATA', 'MISSING_PAYMENT_DATA', 'UNBILLED', 'NO_LINES')",
            name="chk_claim_analysis_data_completeness",
        ),
        CheckConstraint(
            "consistency_status IS NULL OR consistency_status IN ('PERFECT_MATCH', 'ROUNDING_VARIANCE', 'MATERIAL_DISCREPANCY', 'CURRENCY_MISMATCH', 'DATA_INCOMPLETE')",
            name="chk_claim_analysis_consistency_status",
        ),
        CheckConstraint(
            "remittance_status IS NULL OR remittance_status IN ('BALANCED', 'ROUNDING_VARIANCE', 'UNRECONCILED_GAP', 'MISSING_REMITTANCE', 'MISSING_CLAIM_TOTALS')",
            name="chk_claim_analysis_remittance_status",
        ),
        CheckConstraint(
            "(remittance_status IS NULL AND is_remittance_reconciled = FALSE AND remittance_total_adjustments IS NULL AND remittance_unreconciled_delta IS NULL) "
            "OR (remittance_status IS NOT NULL AND ("
            "(remittance_status = 'BALANCED' AND is_remittance_reconciled = TRUE AND remittance_unreconciled_delta IS NOT NULL AND remittance_unreconciled_delta = 0.00 AND remittance_unreconciled_delta <> 'NaN'::numeric AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric) "
            "OR (remittance_status = 'ROUNDING_VARIANCE' AND is_remittance_reconciled = TRUE AND remittance_unreconciled_delta IS NOT NULL AND ABS(remittance_unreconciled_delta) > 0.00 AND ABS(remittance_unreconciled_delta) <= 0.05 AND remittance_unreconciled_delta <> 'NaN'::numeric AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric) "
            "OR (remittance_status = 'UNRECONCILED_GAP' AND is_remittance_reconciled = FALSE AND remittance_unreconciled_delta IS NOT NULL AND ABS(remittance_unreconciled_delta) > 0.05 AND remittance_unreconciled_delta <> 'NaN'::numeric AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric) "
            "OR (remittance_status = 'MISSING_REMITTANCE' AND is_remittance_reconciled = FALSE AND remittance_total_adjustments IS NULL AND remittance_unreconciled_delta IS NULL) "
            "OR (remittance_status = 'MISSING_CLAIM_TOTALS' AND is_remittance_reconciled = FALSE AND remittance_total_adjustments IS NOT NULL AND remittance_total_adjustments >= 0.00 AND remittance_total_adjustments <> 'NaN'::numeric AND remittance_unreconciled_delta IS NULL)"
            "))",
            name="chk_claim_analysis_remittance_integrity",
        ),
        CheckConstraint(
            "assigned_segment IS NULL OR assigned_segment IN ('HIGH_DOLLAR_SURGICAL', 'MULTI_LINE_DIAGNOSTIC', 'EMERGENCY_E_AND_M', 'ROUTINE_OUTPATIENT', 'OTHER')",
            name="chk_claim_analysis_segment",
        ),
        CheckConstraint(
            "segmentation_confidence IS NULL OR (segmentation_confidence >= 0.0 AND segmentation_confidence <= 1.0 AND segmentation_confidence <> 'NaN'::double precision AND segmentation_confidence <> 'Infinity'::double precision AND segmentation_confidence <> '-Infinity'::double precision)",
            name="chk_claim_analysis_confidence_bounds",
        ),
        CheckConstraint(
            "anomaly_score IS NULL OR (anomaly_score >= 0.0 AND anomaly_score <= 1.0 AND anomaly_score <> 'NaN'::double precision AND anomaly_score <> 'Infinity'::double precision AND anomaly_score <> '-Infinity'::double precision)",
            name="chk_claim_analysis_score_bounds",
        ),
        CheckConstraint(
            "anomaly_severity IS NULL OR anomaly_severity IN ('NORMAL', 'LOW', 'MEDIUM', 'HIGH', 'INSUFFICIENT_DATA')",
            name="chk_claim_analysis_anomaly_severity",
        ),
        CheckConstraint(
            "detection_method IS NULL OR detection_method IN ('ROBUST_MAD_PAYER', 'ROBUST_MAD_SERVICE_CODE', 'CMS_PUF_BENCHMARK', 'ISOLATION_FOREST', 'INSUFFICIENT_DATA')",
            name="chk_claim_analysis_detection_method",
        ),
        CheckConstraint(
            "(anomaly_severity IS NULL AND is_anomaly = FALSE) "
            "OR (anomaly_severity IS NOT NULL AND anomaly_severity IN ('NORMAL', 'INSUFFICIENT_DATA') AND is_anomaly = FALSE) "
            "OR (anomaly_severity IS NOT NULL AND anomaly_severity IN ('LOW', 'MEDIUM', 'HIGH') AND is_anomaly = TRUE)",
            name="chk_claim_analysis_anomaly_severity_alignment",
        ),
        Index(
            "uq_claim_analysis_version_intake",
            "intake_id",
            "analysis_version",
            unique=True,
            postgresql_where=text("intake_id IS NOT NULL"),
        ),
        Index(
            "uq_claim_analysis_version_dispute",
            "dispute_claim_id",
            "analysis_version",
            unique=True,
            postgresql_where=text("dispute_claim_id IS NOT NULL"),
        ),
        Index(
            "uq_claim_analysis_latest_intake",
            "intake_id",
            unique=True,
            postgresql_where=text("intake_id IS NOT NULL AND is_latest = TRUE"),
        ),
        Index(
            "uq_claim_analysis_latest_dispute",
            "dispute_claim_id",
            unique=True,
            postgresql_where=text("dispute_claim_id IS NOT NULL AND is_latest = TRUE"),
        ),
        Index(
            "idx_claim_analysis_cohort",
            "anomaly_cohort_key",
            postgresql_where=text("anomaly_cohort_key IS NOT NULL"),
        ),
        Index("idx_claim_analysis_created_at", "created_at"),
        {"schema": "public"},
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    intake_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.claim_intake.intake_id",
            name="fk_claim_analysis_intake",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    dispute_claim_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    dispute_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    analysis_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    is_latest: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    analysis_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="COMPLETED",
        server_default=text("'COMPLETED'"),
    )
    source_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    source_snapshot_canonical: Mapped[str] = mapped_column(Text, nullable=False)
    source_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    currency_consistent: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    header_billed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    header_allowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    header_paid_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    line_total_billed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    line_total_allowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    line_total_paid_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    effective_billed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    effective_billed_source: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="UNAVAILABLE",
        server_default=text("'UNAVAILABLE'"),
    )
    effective_allowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    effective_allowed_source: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="UNAVAILABLE",
        server_default=text("'UNAVAILABLE'"),
    )
    effective_paid_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    effective_paid_source: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="UNAVAILABLE",
        server_default=text("'UNAVAILABLE'"),
    )
    total_disallowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    total_disputed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    payment_ratio_billed: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 6), nullable=True
    )
    payment_ratio_allowed: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 6), nullable=True
    )
    data_completeness: Mapped[str | None] = mapped_column(String(30), nullable=True)
    consistency_status: Mapped[str | None] = mapped_column(String(30), nullable=True)

    remittance_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_remittance_reconciled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    remittance_total_adjustments: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    remittance_unreconciled_delta: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )

    assigned_segment: Mapped[str | None] = mapped_column(String(30), nullable=True)
    segmentation_confidence: Mapped[float | None] = mapped_column(
        Double, nullable=True
    )
    segmentation_model_version: Mapped[str | None] = mapped_column(
        String(50), nullable=True
    )

    is_anomaly: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    anomaly_score: Mapped[float | None] = mapped_column(Double, nullable=True)
    anomaly_severity: Mapped[str | None] = mapped_column(String(30), nullable=True)
    detection_method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    anomaly_cohort_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    anomaly_cohort_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anomaly_model_version: Mapped[str | None] = mapped_column(String(50), nullable=True)

    analysis_details: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    lines: Mapped[list["ClaimLineAnalysis"]] = relationship(
        back_populates="analysis",
        cascade="save-update, merge",
        passive_deletes=True,
    )


class ClaimLineAnalysis(Base):
    """Immutable line-level financial analysis snapshot tied to a single ClaimAnalysis."""

    __tablename__ = "claim_line_analysis"
    __table_args__ = (
        CheckConstraint(
            "(intake_line_id IS NOT NULL AND line_item_id IS NULL) "
            "OR (intake_line_id IS NULL AND line_item_id IS NOT NULL)",
            name="chk_claim_line_analysis_source_exclusivity",
        ),
        CheckConstraint(
            "line_number IS NOT NULL AND line_number >= 1",
            name="chk_claim_line_analysis_line_num",
        ),
        CheckConstraint(
            "currency IS NULL OR (currency IS NOT NULL AND currency ~ '^[A-Z]{3}$')",
            name="chk_claim_line_analysis_currency",
        ),
        CheckConstraint(
            "(billed_amount IS NULL OR (billed_amount >= 0 AND billed_amount <> 'NaN'::numeric)) "
            "AND (allowed_amount IS NULL OR (allowed_amount >= 0 AND allowed_amount <> 'NaN'::numeric)) "
            "AND (paid_amount IS NULL OR paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
            "AND (disputed_amount IS NULL OR (disputed_amount >= 0 AND disputed_amount <> 'NaN'::numeric))",
            name="chk_claim_line_analysis_amounts",
        ),
        CheckConstraint(
            "disallowed_amount IS NULL OR disallowed_amount <> 'NaN'::numeric",
            name="chk_claim_line_analysis_disallowed_finite",
        ),
        CheckConstraint(
            "(payment_ratio_billed IS NULL OR payment_ratio_billed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
            "AND (payment_ratio_allowed IS NULL OR payment_ratio_allowed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric))",
            name="chk_claim_line_analysis_ratios",
        ),
        Index(
            "uq_claim_line_analysis_line",
            "analysis_id",
            "line_number",
            unique=True,
        ),
        Index(
            "idx_claim_line_analysis_intake_line",
            "intake_line_id",
            postgresql_where=text("intake_line_id IS NOT NULL"),
        ),
        Index(
            "idx_claim_line_analysis_dispute_line",
            "line_item_id",
            postgresql_where=text("line_item_id IS NOT NULL"),
        ),
        {"schema": "public"},
    )

    line_analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.claim_analysis.analysis_id",
            name="fk_claim_line_analysis_parent",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    intake_line_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.claim_intake_line.intake_line_id",
            name="fk_claim_line_analysis_intake_line",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    line_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "public.dispute_line_item.line_item_id",
            name="fk_claim_line_analysis_dispute_line",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)

    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    billed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    allowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    paid_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    disallowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    disputed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    payment_ratio_billed: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 6), nullable=True
    )
    payment_ratio_allowed: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 6), nullable=True
    )

    line_details: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    analysis: Mapped["ClaimAnalysis"] = relationship(back_populates="lines")


# ---------------------------------------------------------------------------
# Register ORM-level immutability guards (defence-in-depth layer)
# The PostgreSQL triggers are the primary enforcement; these catch ORM-level
# mutations before they hit the database, providing a faster failure and a
# clearer Python-level error message.
# ---------------------------------------------------------------------------
event.listen(ClaimAnalysis, "before_update", _raise_if_immutable_column_modified)
event.listen(ClaimAnalysis, "before_delete", _raise_on_delete)
event.listen(ClaimLineAnalysis, "before_update", _raise_on_line_update)
event.listen(ClaimLineAnalysis, "before_delete", _raise_on_line_delete)
