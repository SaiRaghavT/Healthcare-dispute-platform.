"""Persist immutable A06 deadline evaluations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "20261124_0024"
down_revision = "20261123_0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "a06_deadline_assessment",
        sa.Column("assessment_id", sa.Uuid(), primary_key=True),
        sa.Column("canonical_claim_id", sa.Uuid(), sa.ForeignKey("public.canonical_claim.canonical_claim_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("inputs", JSONB(), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("canonical_claim_id", "input_hash", name="uq_a06_assessment_input"),
        schema="public",
    )
    op.create_index("ix_a06_assessment_claim_created", "a06_deadline_assessment", ["canonical_claim_id", "created_at"], schema="public")
    op.execute("""
        CREATE FUNCTION public.reject_a06_assessment_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'A06 assessment snapshots are immutable';
        END; $$;
        CREATE TRIGGER reject_a06_assessment_mutation
          BEFORE UPDATE OR DELETE ON public.a06_deadline_assessment
          FOR EACH ROW EXECUTE FUNCTION public.reject_a06_assessment_mutation();
    """)


def downgrade() -> None:
    op.drop_table("a06_deadline_assessment", schema="public")
    op.execute("DROP FUNCTION public.reject_a06_assessment_mutation()")
