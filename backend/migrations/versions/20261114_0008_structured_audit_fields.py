"""Add structured resource context to application audit events.

Revision ID: 20261114_0008
Revises: 20261114_0007
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261114_0008"
down_revision = "20261114_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_auth_audit_event",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="public",
    )
    op.add_column(
        "app_auth_audit_event",
        sa.Column("resource_type", sa.String(32), nullable=True),
        schema="public",
    )
    op.add_column(
        "app_auth_audit_event",
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="public",
    )
    op.add_column(
        "app_auth_audit_event",
        sa.Column("request_id", sa.String(128), nullable=True),
        schema="public",
    )
    op.add_column(
        "app_auth_audit_event",
        sa.Column("outcome", sa.String(16), nullable=True),
        schema="public",
    )
    op.create_foreign_key(
        "fk_app_auth_audit_organization",
        "app_auth_audit_event",
        "organization",
        ["organization_id"],
        ["organization_id"],
        source_schema="public",
        referent_schema="public",
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "chk_app_auth_audit_resource_type",
        "app_auth_audit_event",
        "resource_type IS NULL OR resource_type IN "
        "('STAGED_CLAIM', 'DISPUTE_CLAIM', 'ANALYSIS')",
        schema="public",
    )
    op.create_check_constraint(
        "chk_app_auth_audit_outcome",
        "app_auth_audit_event",
        "outcome IS NULL OR outcome IN ('SUCCESS', 'FAILURE')",
        schema="public",
    )
    op.create_index(
        "idx_app_auth_audit_org_time",
        "app_auth_audit_event",
        ["organization_id", "occurred_at"],
        schema="public",
    )
    op.create_index(
        "idx_app_auth_audit_resource",
        "app_auth_audit_event",
        ["resource_type", "resource_id"],
        schema="public",
    )
    op.create_index(
        "idx_app_auth_audit_request",
        "app_auth_audit_event",
        ["request_id"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_index(
        "idx_app_auth_audit_request",
        table_name="app_auth_audit_event",
        schema="public",
    )
    op.drop_index(
        "idx_app_auth_audit_resource",
        table_name="app_auth_audit_event",
        schema="public",
    )
    op.drop_index(
        "idx_app_auth_audit_org_time",
        table_name="app_auth_audit_event",
        schema="public",
    )
    op.drop_constraint(
        "chk_app_auth_audit_outcome",
        "app_auth_audit_event",
        type_="check",
        schema="public",
    )
    op.drop_constraint(
        "chk_app_auth_audit_resource_type",
        "app_auth_audit_event",
        type_="check",
        schema="public",
    )
    op.drop_constraint(
        "fk_app_auth_audit_organization",
        "app_auth_audit_event",
        type_="foreignkey",
        schema="public",
    )
    op.drop_column("app_auth_audit_event", "outcome", schema="public")
    op.drop_column("app_auth_audit_event", "request_id", schema="public")
    op.drop_column("app_auth_audit_event", "resource_id", schema="public")
    op.drop_column("app_auth_audit_event", "resource_type", schema="public")
    op.drop_column("app_auth_audit_event", "organization_id", schema="public")
