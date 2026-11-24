"""Create A05 Federal IDR Eligibility Determination persistence table.

Revision ID: 20261122_0023
Revises: 20261122_0022
Create Date: 2026-11-22
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20261122_0023"
down_revision = "20261122_0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idr_eligibility_determinations",
        sa.Column("determination_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("provider_organization_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("claim_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("input_hash", sa.String(64), nullable=False, index=True),
        sa.Column("claim_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_eligible", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("statutory_regime", sa.String(64), nullable=False),
        sa.Column("service_type", sa.String(64), nullable=False),
        sa.Column("coverage_type", sa.String(64), nullable=False),
        sa.Column("federal_admin_fee", sa.Numeric(10, 2), nullable=False, server_default=sa.text("15.00")),
        sa.Column("state_specified_process_name", sa.String(128), nullable=True),
        sa.Column("eligibility_rationale", JSONB(), nullable=False),
        sa.Column("exclusion_reasons", JSONB(), nullable=False),
        sa.Column("missing_evidence_required", JSONB(), nullable=False),
        sa.Column("evaluated_facts", JSONB(), nullable=False),
        sa.Column("unresolved_facts", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("estimated_entity_fee_range", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("rule_version", sa.String(64), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 2), nullable=False, server_default=sa.text("1.00")),
        sa.Column("raw_input", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "provider_organization_id",
            "claim_id",
            "input_hash",
            name="uq_a05_determination_tenant_claim_input",
        ),
        schema="public",
    )
    op.create_index(
        "ix_a05_determination_tenant_claim",
        "idr_eligibility_determinations",
        ["provider_organization_id", "claim_id"],
        schema="public",
    )
    op.create_index(
        "ix_a05_determination_tenant_created",
        "idr_eligibility_determinations",
        ["provider_organization_id", "created_at"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_index("ix_a05_determination_tenant_created", table_name="idr_eligibility_determinations", schema="public")
    op.drop_index("ix_a05_determination_tenant_claim", table_name="idr_eligibility_determinations", schema="public")
    op.drop_table("idr_eligibility_determinations", schema="public")
