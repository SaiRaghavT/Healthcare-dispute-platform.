"""Create A04 CARC/RARC Assessment persistence table.

Revision ID: 20261122_0022
Revises: 20261121_0021
Create Date: 2026-11-22
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20261122_0022"
down_revision = "20261121_0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "carc_rarc_assessments",
        sa.Column("assessment_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("provider_organization_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("claim_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("input_hash", sa.String(64), nullable=False, index=True),
        sa.Column("claim_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_downcoded", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("overall_denial_category", sa.String(64), nullable=False),
        sa.Column("primary_disallowance_reason", sa.Text(), nullable=False),
        sa.Column("carc_codes", JSONB(), nullable=False),
        sa.Column("rarc_codes", JSONB(), nullable=False),
        sa.Column("claim_level_codes", JSONB(), nullable=False),
        sa.Column("line_level_codes", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("clinical_rebuttal", sa.Text(), nullable=False),
        sa.Column("recommended_dispute_arguments", JSONB(), nullable=False),
        sa.Column("rule_or_model_version", sa.String(64), nullable=False),
        sa.Column("llm_enhanced", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("confidence", sa.Numeric(5, 2), nullable=False, server_default=sa.text("0.95")),
        sa.Column("source_artifacts", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("raw_input", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "provider_organization_id",
            "claim_id",
            "input_hash",
            name="uq_a04_assessment_tenant_claim_input",
        ),
        schema="public",
    )
    op.create_index(
        "ix_a04_assessment_tenant_claim",
        "carc_rarc_assessments",
        ["provider_organization_id", "claim_id"],
        schema="public",
    )
    op.create_index(
        "ix_a04_assessment_tenant_created",
        "carc_rarc_assessments",
        ["provider_organization_id", "created_at"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_index("ix_a04_assessment_tenant_created", table_name="carc_rarc_assessments", schema="public")
    op.drop_index("ix_a04_assessment_tenant_claim", table_name="carc_rarc_assessments", schema="public")
    op.drop_table("carc_rarc_assessments", schema="public")
