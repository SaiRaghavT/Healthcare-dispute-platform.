"""Allow review status changes on completed canonical A02 analyses."""

import sqlalchemy as sa
from alembic import op

revision = "20261203_0034"
down_revision = "20261126_0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "canonical_claim_analysis",
        sa.Column("review_status", sa.String(24), nullable=True),
        schema="public",
    )
    op.create_check_constraint(
        "chk_canonical_claim_analysis_review_status",
        "canonical_claim_analysis",
        "review_status IS NULL OR (review_status = 'PENDING_REVIEW' AND "
        "COALESCE(result->>'analysis_status' = 'COMPLETED', false))",
        schema="public",
    )
    op.execute("DROP TRIGGER trg_immutable_canonical_claim_analysis ON public.canonical_claim_analysis")
    op.execute("""
        CREATE TRIGGER trg_immutable_canonical_claim_analysis
        BEFORE DELETE ON public.canonical_claim_analysis
        FOR EACH ROW EXECUTE FUNCTION public.fn_protect_canonical_history()
    """)
    op.execute("""
        CREATE TRIGGER trg_immutable_canonical_claim_analysis_snapshot
        BEFORE UPDATE ON public.canonical_claim_analysis FOR EACH ROW
        WHEN ((to_jsonb(OLD) - 'review_status') IS DISTINCT FROM (to_jsonb(NEW) - 'review_status'))
        EXECUTE FUNCTION public.fn_protect_canonical_history()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_immutable_canonical_claim_analysis_snapshot ON public.canonical_claim_analysis")
    op.execute("DROP TRIGGER trg_immutable_canonical_claim_analysis ON public.canonical_claim_analysis")
    op.execute("""
        CREATE TRIGGER trg_immutable_canonical_claim_analysis
        BEFORE UPDATE OR DELETE ON public.canonical_claim_analysis
        FOR EACH ROW EXECUTE FUNCTION public.fn_protect_canonical_history()
    """)
    op.drop_constraint(
        "chk_canonical_claim_analysis_review_status",
        "canonical_claim_analysis",
        schema="public",
        type_="check",
    )
    op.drop_column("canonical_claim_analysis", "review_status", schema="public")
