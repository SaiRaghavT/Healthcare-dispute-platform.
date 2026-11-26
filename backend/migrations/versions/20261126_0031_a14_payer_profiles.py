"""Persist immutable A14 payer cohort profile versions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261126_0031"
down_revision = "20261126_0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payer_intelligence_profiles",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payer_organization_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "profile_id", "version"),
        sa.ForeignKeyConstraint(["organization_id"], ["public.organization.organization_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["payer_organization_id"], ["public.organization.organization_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["public.app_user.user_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("version >= 1", name="chk_a14_profile_version"),
        schema="public",
    )
    op.execute("""
        CREATE FUNCTION public.fn_protect_a14_profile_versions() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'A14 profile versions are immutable' USING ERRCODE = '23514';
        END;
        $$;
        CREATE TRIGGER trg_protect_a14_profile_versions
        BEFORE UPDATE OR DELETE OR TRUNCATE ON public.payer_intelligence_profiles
        FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a14_profile_versions();
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.payer_intelligence_profiles IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.payer_intelligence_profiles) THEN
                RAISE EXCEPTION 'Archive A14 profile history before downgrading';
            END IF;
        END;
        $$
    """)
    op.drop_table("payer_intelligence_profiles", schema="public")
    op.execute("DROP FUNCTION public.fn_protect_a14_profile_versions()")
