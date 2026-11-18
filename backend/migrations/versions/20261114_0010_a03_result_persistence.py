"""A03 underpayment detection persistence tables.

Revision ID: 20261114_0010
Revises: 20261114_0009
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20261114_0010"
down_revision: Union[str, Sequence[str], None] = "20261114_0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. contractual_benchmark
    # ------------------------------------------------------------------
    op.create_table(
        "contractual_benchmark",
        sa.Column("benchmark_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("benchmark_version", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column(
            "verification_status",
            sa.String(length=30),
            server_default=sa.text("'PENDING_REVIEW'"),
            nullable=False,
        ),
        sa.Column("source_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_document_hash", sa.String(length=64), nullable=False),
        sa.Column("payer_identifier", sa.String(length=255), nullable=False),
        sa.Column("provider_identifier", sa.String(length=255), nullable=True),
        sa.Column("service_code", sa.String(length=50), nullable=False),
        sa.Column(
            "modifiers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("expected_allowed_amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("expected_amount_basis", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "benchmark_id",
            "benchmark_version",
            name="pk_contractual_benchmark",
        ),
        sa.UniqueConstraint(
            "benchmark_id",
            "benchmark_version",
            name="uq_contractual_benchmark_id_version",
        ),
        sa.CheckConstraint(
            "benchmark_version >= 1",
            name="chk_contractual_benchmark_version_positive",
        ),
        sa.CheckConstraint(
            "source_type IN ('PAYER_CONTRACT', 'PROVIDER_CONTRACT', 'CONTRACT_AMENDMENT', 'OTHER_VERIFIED_CONTRACT')",
            name="chk_contractual_benchmark_source_type",
        ),
        sa.CheckConstraint(
            "verification_status IN ('VERIFIED', 'PENDING_REVIEW', 'REJECTED', 'EXPIRED')",
            name="chk_contractual_benchmark_verification_status",
        ),
        sa.CheckConstraint(
            "source_document_hash ~ '^[a-fA-F0-9]{64}$'",
            name="chk_contractual_benchmark_source_hash",
        ),
        sa.CheckConstraint(
            "length(trim(payer_identifier)) > 0",
            name="chk_contractual_benchmark_payer_not_blank",
        ),
        sa.CheckConstraint(
            "provider_identifier IS NULL OR length(trim(provider_identifier)) > 0",
            name="chk_contractual_benchmark_provider_not_blank",
        ),
        sa.CheckConstraint(
            "length(trim(service_code)) > 0",
            name="chk_contractual_benchmark_service_code_not_blank",
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="chk_contractual_benchmark_effective_dates",
        ),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'",
            name="chk_contractual_benchmark_currency",
        ),
        sa.CheckConstraint(
            "expected_allowed_amount >= 0",
            name="chk_contractual_benchmark_non_negative_amount",
        ),
        sa.CheckConstraint(
            "length(trim(expected_amount_basis)) > 0",
            name="chk_contractual_benchmark_amount_basis",
        ),
        schema="public",
    )
    op.create_index(
        "idx_contractual_benchmark_lookup",
        "contractual_benchmark",
        ["payer_identifier", "service_code", "currency", "verification_status"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_contractual_benchmark_provider",
        "contractual_benchmark",
        ["provider_identifier"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_contractual_benchmark_effective_dates",
        "contractual_benchmark",
        ["effective_from", "effective_to"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_contractual_benchmark_source_document",
        "contractual_benchmark",
        ["source_document_id"],
        unique=False,
        schema="public",
    )

    # ------------------------------------------------------------------
    # 2. underpayment_assessment
    # ------------------------------------------------------------------
    op.create_table(
        "underpayment_assessment",
        sa.Column(
            "assessment_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("analysis_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "assessment_version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "is_latest",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "assessment_status",
            sa.String(length=30),
            server_default=sa.text("'COMPLETED'"),
            nullable=False,
        ),
        sa.Column("analysis_version", sa.Integer(), nullable=False),
        sa.Column("source_snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column(
            "total_potential_underpayment",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column(
            "finding_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "limitations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "reference_signals",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "assessment_details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "federal_idr_eligibility_assessed",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("assessment_id", name="pk_underpayment_assessment"),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["public.claim_analysis.analysis_id"],
            name="fk_underpayment_assessment_analysis",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "analysis_id",
            "assessment_version",
            name="uq_underpayment_assessment_analysis_version",
        ),
        sa.CheckConstraint(
            "assessment_version >= 1",
            name="chk_underpayment_assessment_version_positive",
        ),
        sa.CheckConstraint(
            "analysis_version >= 1",
            name="chk_underpayment_assessment_analysis_version_positive",
        ),
        sa.CheckConstraint(
            "source_snapshot_hash ~ '^[a-fA-F0-9]{64}$'",
            name="chk_underpayment_assessment_snapshot_hash_format",
        ),
        sa.CheckConstraint(
            "assessment_status IN ('COMPLETED', 'PARTIAL', 'INSUFFICIENT_DATA', 'FAILED')",
            name="chk_underpayment_assessment_status",
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="chk_underpayment_assessment_currency_format",
        ),
        sa.CheckConstraint(
            "total_potential_underpayment IS NULL OR total_potential_underpayment >= 0",
            name="chk_underpayment_assessment_non_negative_total",
        ),
        sa.CheckConstraint(
            "(total_potential_underpayment IS NULL) OR (currency IS NOT NULL AND total_potential_underpayment >= 0)",
            name="chk_underpayment_assessment_currency_integrity",
        ),
        sa.CheckConstraint(
            "federal_idr_eligibility_assessed = FALSE",
            name="chk_underpayment_assessment_no_idr_eligibility",
        ),
        schema="public",
    )
    op.create_index(
        "uq_underpayment_assessment_latest",
        "underpayment_assessment",
        ["analysis_id"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("is_latest = TRUE"),
    )
    op.create_index(
        "idx_underpayment_assessment_analysis",
        "underpayment_assessment",
        ["analysis_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_underpayment_assessment_org",
        "underpayment_assessment",
        ["provider_organization_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_underpayment_assessment_created_at",
        "underpayment_assessment",
        ["created_at"],
        unique=False,
        schema="public",
    )

    # ------------------------------------------------------------------
    # 3. underpayment_finding
    # ------------------------------------------------------------------
    op.create_table(
        "underpayment_finding",
        sa.Column(
            "finding_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("assessment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=True),
        sa.Column("finding_type", sa.String(length=50), nullable=False),
        sa.Column("evidence_confidence", sa.String(length=30), nullable=False),
        sa.Column("analysis_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("analysis_version", sa.Integer(), nullable=False),
        sa.Column("source_snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("benchmark_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("benchmark_version", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column(
            "expected_allowed_amount",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column(
            "actual_allowed_amount",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column(
            "actual_paid_amount",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column(
            "potential_underpayment_amount",
            sa.Numeric(precision=18, scale=2),
            nullable=True,
        ),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column(
            "evidence_references",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "requires_human_review",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("finding_id", name="pk_underpayment_finding"),
        sa.ForeignKeyConstraint(
            ["assessment_id"],
            ["public.underpayment_assessment.assessment_id"],
            name="fk_underpayment_finding_assessment",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "finding_type IN ('POTENTIAL_UNDERPAYMENT', 'PAYMENT_VARIANCE', 'INSUFFICIENT_EVIDENCE')",
            name="chk_underpayment_finding_type",
        ),
        sa.CheckConstraint(
            "evidence_confidence IN ('HIGH', 'MEDIUM', 'LOW', 'INSUFFICIENT')",
            name="chk_underpayment_finding_confidence",
        ),
        sa.CheckConstraint(
            "line_number IS NULL OR line_number >= 1",
            name="chk_underpayment_finding_line_number",
        ),
        sa.CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="chk_underpayment_finding_currency",
        ),
        sa.CheckConstraint(
            "(expected_allowed_amount IS NULL OR expected_allowed_amount >= 0) "
            "AND (actual_allowed_amount IS NULL OR actual_allowed_amount >= 0) "
            "AND (actual_paid_amount IS NULL OR actual_paid_amount >= 0)",
            name="chk_underpayment_finding_non_negative_amounts",
        ),
        sa.CheckConstraint(
            "potential_underpayment_amount IS NULL OR potential_underpayment_amount > 0",
            name="chk_underpayment_finding_positive_underpayment",
        ),
        sa.CheckConstraint(
            "(finding_type = 'POTENTIAL_UNDERPAYMENT' "
            "AND benchmark_id IS NOT NULL "
            "AND benchmark_version IS NOT NULL "
            "AND expected_allowed_amount IS NOT NULL "
            "AND actual_allowed_amount IS NOT NULL "
            "AND potential_underpayment_amount IS NOT NULL) "
            "OR (finding_type <> 'POTENTIAL_UNDERPAYMENT')",
            name="chk_underpayment_finding_potential_underpayment_completeness",
        ),
        schema="public",
    )
    op.create_index(
        "idx_underpayment_finding_assessment",
        "underpayment_finding",
        ["assessment_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_underpayment_finding_benchmark",
        "underpayment_finding",
        ["benchmark_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "idx_underpayment_finding_analysis",
        "underpayment_finding",
        ["analysis_id"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    # ------------------------------------------------------------------
    # Reverse topological drop: child -> parent -> independent
    # ------------------------------------------------------------------
    op.drop_index(
        "idx_underpayment_finding_analysis",
        table_name="underpayment_finding",
        schema="public",
    )
    op.drop_index(
        "idx_underpayment_finding_benchmark",
        table_name="underpayment_finding",
        schema="public",
    )
    op.drop_index(
        "idx_underpayment_finding_assessment",
        table_name="underpayment_finding",
        schema="public",
    )
    op.drop_table("underpayment_finding", schema="public")

    op.drop_index(
        "idx_underpayment_assessment_created_at",
        table_name="underpayment_assessment",
        schema="public",
    )
    op.drop_index(
        "idx_underpayment_assessment_org",
        table_name="underpayment_assessment",
        schema="public",
    )
    op.drop_index(
        "idx_underpayment_assessment_analysis",
        table_name="underpayment_assessment",
        schema="public",
    )
    op.drop_index(
        "uq_underpayment_assessment_latest",
        table_name="underpayment_assessment",
        schema="public",
    )
    op.drop_table("underpayment_assessment", schema="public")

    op.drop_index(
        "idx_contractual_benchmark_source_document",
        table_name="contractual_benchmark",
        schema="public",
    )
    op.drop_index(
        "idx_contractual_benchmark_effective_dates",
        table_name="contractual_benchmark",
        schema="public",
    )
    op.drop_index(
        "idx_contractual_benchmark_provider",
        table_name="contractual_benchmark",
        schema="public",
    )
    op.drop_index(
        "idx_contractual_benchmark_lookup",
        table_name="contractual_benchmark",
        schema="public",
    )
    op.drop_table("contractual_benchmark", schema="public")

