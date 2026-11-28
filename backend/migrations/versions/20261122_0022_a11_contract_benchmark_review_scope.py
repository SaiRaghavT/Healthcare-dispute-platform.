"""Add tenant and reviewer provenance to contractual benchmarks.

Revision ID: 20261122_0022
Revises: 20261121_0021
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261122_0022"
down_revision = "20261121_0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "contractual_benchmark",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="public",
    )
    op.add_column(
        "contractual_benchmark",
        sa.Column("verified_by", postgresql.UUID(as_uuid=True), nullable=True),
        schema="public",
    )
    op.add_column(
        "contractual_benchmark",
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        schema="public",
    )
    op.add_column(
        "contractual_benchmark",
        sa.Column("source_page", sa.Integer(), nullable=True),
        schema="public",
    )
    op.add_column(
        "contractual_benchmark",
        sa.Column("source_chunk_id", sa.String(length=256), nullable=True),
        schema="public",
    )
    op.add_column(
        "contractual_benchmark",
        sa.Column("source_text", sa.Text(), nullable=True),
        schema="public",
    )
    op.create_foreign_key(
        "fk_contractual_benchmark_organization",
        "contractual_benchmark",
        "organization",
        ["organization_id"],
        ["organization_id"],
        source_schema="public",
        referent_schema="public",
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_contractual_benchmark_verified_by",
        "contractual_benchmark",
        "app_user",
        ["verified_by"],
        ["user_id"],
        source_schema="public",
        referent_schema="public",
        ondelete="RESTRICT",
    )
    op.create_index(
        "idx_contractual_benchmark_org_status_lookup",
        "contractual_benchmark",
        [
            "organization_id",
            "verification_status",
            "payer_identifier",
            "service_code",
            "currency",
        ],
        schema="public",
    )

    # Backfill tenant ownership only when the source document provides an
    # authoritative organization. Unmappable legacy rows remain unscoped and
    # are excluded by the production A03 repository.
    op.execute(
        sa.text(
            """
            UPDATE public.contractual_benchmark AS benchmark
            SET organization_id = document.organization_id
            FROM public.document AS document
            WHERE benchmark.organization_id IS NULL
              AND benchmark.source_document_id = document.document_id
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        "idx_contractual_benchmark_org_status_lookup",
        table_name="contractual_benchmark",
        schema="public",
    )
    op.drop_constraint(
        "fk_contractual_benchmark_verified_by",
        "contractual_benchmark",
        schema="public",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_contractual_benchmark_organization",
        "contractual_benchmark",
        schema="public",
        type_="foreignkey",
    )
    op.drop_column("contractual_benchmark", "source_text", schema="public")
    op.drop_column("contractual_benchmark", "source_chunk_id", schema="public")
    op.drop_column("contractual_benchmark", "source_page", schema="public")
    op.drop_column("contractual_benchmark", "verified_at", schema="public")
    op.drop_column("contractual_benchmark", "verified_by", schema="public")
    op.drop_column("contractual_benchmark", "organization_id", schema="public")
