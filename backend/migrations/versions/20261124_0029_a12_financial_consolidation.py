"""Persist immutable A12 financial consolidation versions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261124_0029"
down_revision = "20261124_0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "consolidated_financial_analyses",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("consolidation_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("result", JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "consolidation_id", "version"),
        sa.ForeignKeyConstraint(["organization_id"], ["public.organization.organization_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["public.app_user.user_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("version >= 1", name="chk_a12_consolidation_version"),
        schema="public",
    )
    op.execute("""
        CREATE FUNCTION public.fn_protect_a12_consolidation_versions() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'A12 consolidation versions are immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_protect_a12_consolidation_versions
        BEFORE UPDATE OR DELETE OR TRUNCATE ON public.consolidated_financial_analyses
        FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a12_consolidation_versions()
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.consolidated_financial_analyses IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.consolidated_financial_analyses) THEN
                RAISE EXCEPTION 'Archive A12 consolidation history before downgrading';
            END IF;
        END;
        $$
    """)
    op.drop_table("consolidated_financial_analyses", schema="public")
    op.execute("DROP FUNCTION public.fn_protect_a12_consolidation_versions()")
