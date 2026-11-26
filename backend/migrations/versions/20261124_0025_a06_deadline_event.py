"""Record reviewed receipt and Federal IDR evidence events."""

import sqlalchemy as sa
from alembic import op


revision = "20261124_0025"
down_revision = "20261124_0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "a06_deadline_event",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("canonical_claim_id", sa.Uuid(), sa.ForeignKey("public.canonical_claim.canonical_claim_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("scope_key", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("document_sha256", sa.String(64), nullable=False),
        sa.Column("source_reference", sa.String(256), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("canonical_claim_id", "scope_key", "event_type", name="uq_a06_event_scope"),
        schema="public",
    )
    op.execute("""
        CREATE TRIGGER reject_a06_event_mutation
        BEFORE UPDATE OR DELETE ON public.a06_deadline_event
        FOR EACH ROW EXECUTE FUNCTION public.reject_a06_assessment_mutation()
    """)


def downgrade() -> None:
    op.drop_table("a06_deadline_event", schema="public")
