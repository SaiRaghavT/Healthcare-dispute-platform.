
"""
SQLAlchemy models for Agent A03 - Underpayment Detection.

Responsibilities:
- Persist immutable UnderpaymentAssessment results separately from A02.
- Persist line-level UnderpaymentFindingRecord child rows atomically.
- Preserve exact A02 analysis provenance.
- Store verified contractual reimbursement benchmarks.
- Preserve benchmark source-document provenance and version history.
- Support tenant isolation through provider_organization_id.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.core.base import Base


class ContractualBenchmarkRecord(Base):
    """
    Versioned contractual reimbursement benchmark.

    One record represents one benchmark version and one applicable
    reimbursement rate.

    Verification must be performed through a trusted review workflow.
    Creating a record does not automatically make it verified.

    Only records with verification_status='VERIFIED' may be used
    as authoritative contractual evidence by A03.
    """

    __tablename__ = "contractual_benchmark"
    __table_args__ = (
        CheckConstraint(
            "benchmark_version >= 1",
            name="chk_contractual_benchmark_version_positive",
        ),
        CheckConstraint(
            "source_type IN "
            "('PAYER_CONTRACT', 'PROVIDER_CONTRACT', "
            "'CONTRACT_AMENDMENT', 'OTHER_VERIFIED_CONTRACT')",
            name="chk_contractual_benchmark_source_type",
        ),
        CheckConstraint(
            "verification_status IN "
            "('VERIFIED', 'PENDING_REVIEW', 'REJECTED', 'EXPIRED')",
            name="chk_contractual_benchmark_verification_status",
        ),
        CheckConstraint(
            "source_document_hash ~ '^[a-fA-F0-9]{64}$'",
            name="chk_contractual_benchmark_source_hash",
        ),
        CheckConstraint(
            "length(trim(payer_identifier)) > 0",
            name="chk_contractual_benchmark_payer_not_blank",
        ),
        CheckConstraint(
            "provider_identifier IS NULL "
            "OR length(trim(provider_identifier)) > 0",
            name="chk_contractual_benchmark_provider_not_blank",
        ),
        CheckConstraint(
            "length(trim(service_code)) > 0",
            name="chk_contractual_benchmark_service_code_not_blank",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="chk_contractual_benchmark_effective_dates",
        ),
        CheckConstraint(
            "currency ~ '^[A-Z]{3}$'",
            name="chk_contractual_benchmark_currency",
        ),
        CheckConstraint(
            "expected_allowed_amount >= 0",
            name="chk_contractual_benchmark_non_negative_amount",
        ),
        CheckConstraint(
            "length(trim(expected_amount_basis)) > 0",
            name="chk_contractual_benchmark_amount_basis",
        ),
        UniqueConstraint(
            "benchmark_id",
            "benchmark_version",
            name="uq_contractual_benchmark_id_version",
        ),
        Index(
            "idx_contractual_benchmark_lookup",
            "payer_identifier",
            "service_code",
            "currency",
            "verification_status",
        ),
        Index(
            "idx_contractual_benchmark_org_status_lookup",
            "organization_id",
            "verification_status",
            "payer_identifier",
            "service_code",
            "currency",
        ),
        Index(
            "idx_contractual_benchmark_provider",
            "provider_identifier",
        ),
        Index(
            "idx_contractual_benchmark_effective_dates",
            "effective_from",
            "effective_to",
        ),
        Index(
            "idx_contractual_benchmark_source_document",
            "source_document_id",
        ),
        {"schema": "public"},
    )

    benchmark_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        nullable=False,
    )

    benchmark_version: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        nullable=False,
    )

    source_type: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    verification_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="PENDING_REVIEW",
        server_default=text("'PENDING_REVIEW'"),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"),
        nullable=True,
    )

    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.app_user.user_id", ondelete="RESTRICT"),
        nullable=True,
    )

    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    source_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    source_document_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)

    source_chunk_id: Mapped[str | None] = mapped_column(String(256), nullable=True)

    source_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    payer_identifier: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    provider_identifier: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    service_code: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    modifiers: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )

    effective_from: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    effective_to: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )

    expected_allowed_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
    )

    expected_amount_basis: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class UnderpaymentAssessment(Base):
    """
    Immutable assessment of potential contractual underpayments
    for a persisted A02 analysis.
    """

    __tablename__ = "underpayment_assessment"
    __table_args__ = (
        ForeignKeyConstraint(
            ["legacy_analysis_id"],
            ["public.claim_analysis.analysis_id"],
            name="fk_underpayment_assessment_analysis",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(["canonical_analysis_id"], ["public.canonical_claim_analysis.analysis_id"],
            name="fk_underpayment_assessment_canonical_analysis", ondelete="RESTRICT"),
        CheckConstraint("(analysis_kind='LEGACY' AND legacy_analysis_id=analysis_id AND legacy_analysis_id IS NOT NULL AND canonical_analysis_id IS NULL) OR (analysis_kind='CANONICAL_CLAIM' AND canonical_analysis_id=analysis_id AND canonical_analysis_id IS NOT NULL AND legacy_analysis_id IS NULL)", name="chk_underpayment_assessment_analysis_kind"),
        CheckConstraint(
            "assessment_version >= 1",
            name="chk_underpayment_assessment_version_positive",
        ),
        CheckConstraint(
            "analysis_version >= 1",
            name="chk_underpayment_assessment_analysis_version_positive",
        ),
        CheckConstraint(
            "source_snapshot_hash ~ '^[a-fA-F0-9]{64}$'",
            name="chk_underpayment_assessment_snapshot_hash_format",
        ),
        CheckConstraint(
            "assessment_status IN "
            "('COMPLETED', 'PARTIAL', 'INSUFFICIENT_DATA', 'FAILED')",
            name="chk_underpayment_assessment_status",
        ),
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="chk_underpayment_assessment_currency_format",
        ),
        CheckConstraint(
            "total_potential_underpayment IS NULL "
            "OR total_potential_underpayment >= 0",
            name="chk_underpayment_assessment_non_negative_total",
        ),
        CheckConstraint(
            "(total_potential_underpayment IS NULL) "
            "OR (currency IS NOT NULL "
            "AND total_potential_underpayment >= 0)",
            name="chk_underpayment_assessment_currency_integrity",
        ),
        CheckConstraint(
            "federal_idr_eligibility_assessed = FALSE",
            name="chk_underpayment_assessment_no_idr_eligibility",
        ),
        UniqueConstraint(
            "analysis_id",
            "assessment_version",
            name="uq_underpayment_assessment_analysis_version",
        ),
        Index(
            "uq_underpayment_assessment_latest",
            "analysis_id",
            unique=True,
            postgresql_where=text("is_latest = TRUE"),
        ),
        Index(
            "idx_underpayment_assessment_analysis",
            "analysis_id",
        ),
        Index(
            "idx_underpayment_assessment_org",
            "provider_organization_id",
        ),
        Index(
            "idx_underpayment_assessment_created_at",
            "created_at",
        ),
        {"schema": "public"},
    )

    assessment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    analysis_kind: Mapped[str] = mapped_column(String(30), nullable=False, default="LEGACY", server_default=text("'LEGACY'"))
    legacy_analysis_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    canonical_analysis_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    provider_organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    assessment_version: Mapped[int] = mapped_column(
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

    assessment_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="COMPLETED",
        server_default=text("'COMPLETED'"),
    )

    analysis_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    source_snapshot_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    currency: Mapped[str | None] = mapped_column(
        String(3),
        nullable=True,
    )

    total_potential_underpayment: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
    )

    finding_counts: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    summary: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    limitations: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )

    reference_signals: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )

    assessment_details: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    federal_idr_eligibility_assessed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    assessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    findings: Mapped[list[UnderpaymentFindingRecord]] = relationship(
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="UnderpaymentFindingRecord.line_number",
    )


class UnderpaymentFindingRecord(Base):
    """
    Individual service-line finding for an UnderpaymentAssessment.
    """

    __tablename__ = "underpayment_finding"
    __table_args__ = (
        ForeignKeyConstraint(
            ["assessment_id"],
            ["public.underpayment_assessment.assessment_id"],
            name="fk_underpayment_finding_assessment",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "finding_type IN "
            "('POTENTIAL_UNDERPAYMENT', 'PAYMENT_VARIANCE', "
            "'INSUFFICIENT_EVIDENCE')",
            name="chk_underpayment_finding_type",
        ),
        CheckConstraint(
            "evidence_confidence IN ('HIGH', 'MEDIUM', 'LOW', 'INSUFFICIENT')",
            name="chk_underpayment_finding_confidence",
        ),
        CheckConstraint(
            "line_number IS NULL OR line_number >= 1",
            name="chk_underpayment_finding_line_number",
        ),
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="chk_underpayment_finding_currency",
        ),
        CheckConstraint(
            "(expected_allowed_amount IS NULL "
            "OR expected_allowed_amount >= 0) "
            "AND (actual_allowed_amount IS NULL "
            "OR actual_allowed_amount >= 0) "
            "AND (actual_paid_amount IS NULL "
            "OR actual_paid_amount >= 0)",
            name="chk_underpayment_finding_non_negative_amounts",
        ),
        CheckConstraint(
            "potential_underpayment_amount IS NULL "
            "OR potential_underpayment_amount > 0",
            name="chk_underpayment_finding_positive_underpayment",
        ),
        CheckConstraint(
            "(finding_type = 'POTENTIAL_UNDERPAYMENT' "
            "AND benchmark_id IS NOT NULL "
            "AND benchmark_version IS NOT NULL "
            "AND expected_allowed_amount IS NOT NULL "
            "AND actual_allowed_amount IS NOT NULL "
            "AND potential_underpayment_amount IS NOT NULL) "
            "OR (finding_type <> 'POTENTIAL_UNDERPAYMENT')",
            name="chk_underpayment_finding_potential_underpayment_completeness",
        ),
        Index(
            "idx_underpayment_finding_assessment",
            "assessment_id",
        ),
        Index(
            "idx_underpayment_finding_benchmark",
            "benchmark_id",
        ),
        Index(
            "idx_underpayment_finding_analysis",
            "analysis_id",
        ),
        {"schema": "public"},
    )

    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )

    assessment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    line_number: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    finding_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    evidence_confidence: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    analysis_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    source_snapshot_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    benchmark_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )

    benchmark_version: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    currency: Mapped[str | None] = mapped_column(
        String(3),
        nullable=True,
    )

    expected_allowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
    )

    actual_allowed_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
    )

    actual_paid_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
    )

    potential_underpayment_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
    )

    explanation: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    evidence_references: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )

    requires_human_review: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )

    assessment: Mapped[UnderpaymentAssessment] = relationship(
        back_populates="findings",
    )
