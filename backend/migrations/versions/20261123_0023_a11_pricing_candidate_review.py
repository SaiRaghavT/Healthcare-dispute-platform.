"""Persist A11 contract-pricing candidates for human review.

Revision ID: 20261123_0023
Revises: 20261122_0022
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261123_0023"
down_revision = "20261122_0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "a11_contract_pricing_candidate",
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dispute_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_document_hash", sa.String(length=64), nullable=False),
        sa.Column("candidate_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("candidate_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("review_status", sa.String(length=24), nullable=False, server_default="PENDING_REVIEW"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")),
        sa.Column("reviewed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("benchmark_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("benchmark_version", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'VERIFIED', 'REJECTED', 'STALE')",
            name="chk_a11_candidate_review_status",
        ),
        sa.CheckConstraint(
            "source_document_hash ~ '^[a-fA-F0-9]{64}$'",
            name="chk_a11_candidate_source_hash",
        ),
        sa.CheckConstraint(
            "(benchmark_id IS NULL) = (benchmark_version IS NULL)",
            name="chk_a11_candidate_benchmark_reference_pair",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["public.organization.organization_id"],
            name="fk_a11_candidate_organization", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["dispute_id"], ["public.dispute_case.dispute_id"],
            name="fk_a11_candidate_dispute", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["public.app_user.user_id"],
            name="fk_a11_candidate_reviewer", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["benchmark_id", "benchmark_version"],
            ["public.contractual_benchmark.benchmark_id", "public.contractual_benchmark.benchmark_version"],
            name="fk_a11_candidate_verified_benchmark", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("candidate_id", name="pk_a11_contract_pricing_candidate"),
        sa.UniqueConstraint(
            "organization_id", "dispute_id", "candidate_fingerprint",
            name="uq_a11_candidate_scope_fingerprint",
        ),
        schema="public",
    )
    op.create_index(
        "idx_a11_candidate_review_queue",
        "a11_contract_pricing_candidate",
        ["organization_id", "dispute_id", "review_status", "created_at"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_index(
        "idx_a11_candidate_review_queue",
        table_name="a11_contract_pricing_candidate",
        schema="public",
    )
    op.drop_table("a11_contract_pricing_candidate", schema="public")
