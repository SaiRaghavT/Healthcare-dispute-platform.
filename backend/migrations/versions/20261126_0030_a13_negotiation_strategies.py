"""Persist immutable A13 strategy versions and register confidential access."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261126_0030"
down_revision = "20261124_0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "negotiation_strategies",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("strategy_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("dispute_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("summary", JSONB(), nullable=False),
        sa.Column("confidential_terms", JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "strategy_id", "version"),
        sa.ForeignKeyConstraint(["organization_id"], ["public.organization.organization_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["dispute_id"], ["public.dispute_case.dispute_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["public.app_user.user_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("version >= 1", name="chk_a13_strategy_version"),
        schema="public",
    )
    op.execute("""
        CREATE FUNCTION public.fn_protect_a13_strategy_versions() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'A13 strategy versions are immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER trg_protect_a13_strategy_versions
        BEFORE UPDATE OR DELETE OR TRUNCATE ON public.negotiation_strategies
        FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a13_strategy_versions()
    """)
    op.execute("""
        REVOKE ALL ON TABLE public.negotiation_strategies FROM PUBLIC;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'healthcare_app') THEN
                REVOKE ALL ON TABLE public.negotiation_strategies FROM healthcare_app;
            END IF;
        END;
        $$;
        INSERT INTO public.app_permission (code, description)
        VALUES ('negotiation:floor', 'Create strategies and view confidential provider settlement floors')
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.negotiation_strategies IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.negotiation_strategies) THEN
                RAISE EXCEPTION 'Archive A13 strategy history before downgrading';
            END IF;
        END;
        $$
    """)
    op.execute("DELETE FROM public.app_permission WHERE code = 'negotiation:floor'")
    op.drop_table("negotiation_strategies", schema="public")
    op.execute("DROP FUNCTION public.fn_protect_a13_strategy_versions()")
