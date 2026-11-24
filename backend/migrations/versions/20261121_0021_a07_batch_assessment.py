"""Create A07 Batch Assessment persistence table.

Revision ID: 20261121_0021
Revises: 20261119_0019
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20261121_0021"
down_revision = "20261119_0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "a07_batch_assessment",
        sa.Column("assessment_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False, index=True),
        sa.Column("generation_run_id", sa.String(64), nullable=False, index=True),
        sa.Column("input_hash", sa.String(64), nullable=False, index=True),
        sa.Column("governing_framework", sa.String(64), nullable=False),
        sa.Column("claims_evaluated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lines_evaluated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("proposed_batches", JSONB(), nullable=False),
        sa.Column("incompatible_claims", JSONB(), nullable=False),
        sa.Column("unassigned_line_items", JSONB(), nullable=False),
        sa.Column("llm_metadata", JSONB(), nullable=False),
        sa.Column("calculation_trace", JSONB(), nullable=False),
        sa.Column("human_review_status", sa.String(32), nullable=False, server_default="PENDING"),
        sa.Column("reviewer_decision", sa.String(32), nullable=True),
        sa.Column("reviewer_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "input_hash", name="uq_a07_assessment_tenant_input"),
        schema="public",
    )
    op.create_index(
        "ix_a07_assessment_tenant_created",
        "a07_batch_assessment",
        ["tenant_id", "created_at"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_index("ix_a07_assessment_tenant_created", table_name="a07_batch_assessment", schema="public")
    op.drop_table("a07_batch_assessment", schema="public")
