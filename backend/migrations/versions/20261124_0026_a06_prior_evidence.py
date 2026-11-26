"""Store reviewer-attested prior dispute matching facts on A06 events."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "20261124_0026"
down_revision = "20261124_0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("a06_deadline_event", sa.Column("prior_dispute_facts", JSONB()), schema="public")
    op.add_column("a06_deadline_event", sa.Column("relief_facts", JSONB()), schema="public")
    op.add_column(
        "a06_deadline_event", sa.Column("prior_dispute_key", sa.String(256), nullable=False, server_default=""),
        schema="public",
    )
    op.drop_constraint("uq_a06_event_scope", "a06_deadline_event", schema="public")
    op.create_unique_constraint(
        "uq_a06_event_scope", "a06_deadline_event",
        ["canonical_claim_id", "scope_key", "event_type", "prior_dispute_key"], schema="public",
    )


def downgrade() -> None:
    op.drop_constraint("uq_a06_event_scope", "a06_deadline_event", schema="public")
    op.create_unique_constraint(
        "uq_a06_event_scope", "a06_deadline_event",
        ["canonical_claim_id", "scope_key", "event_type"], schema="public",
    )
    op.drop_column("a06_deadline_event", "prior_dispute_key", schema="public")
    op.drop_column("a06_deadline_event", "prior_dispute_facts", schema="public")
    op.drop_column("a06_deadline_event", "relief_facts", schema="public")
