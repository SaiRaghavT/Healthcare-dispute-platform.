"""Persist A15 package versions and authorized human sign-offs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261126_0032"
down_revision = "20261126_0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idr_packages",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("draft", JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "package_id", "version"),
        sa.ForeignKeyConstraint(["organization_id"], ["public.organization.organization_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["public.app_user.user_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("version >= 1", name="chk_a15_package_version"),
        sa.CheckConstraint("manifest_sha256 ~ '^[a-f0-9]{64}$'", name="chk_a15_manifest_hash"),
        schema="public",
    )
    op.create_table(
        "idr_package_signoffs",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "package_id", "version"),
        sa.ForeignKeyConstraint(
            ["organization_id", "package_id", "version"],
            ["public.idr_packages.organization_id", "public.idr_packages.package_id", "public.idr_packages.version"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["reviewer_id"], ["public.app_user.user_id"], ondelete="RESTRICT"),
        schema="public",
    )
    op.execute("""
        CREATE FUNCTION public.fn_protect_a15_package_history() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'A15 package and sign-off history is immutable' USING ERRCODE = '23514';
        END;
        $$;
        CREATE TRIGGER trg_protect_a15_package_versions
        BEFORE UPDATE OR DELETE OR TRUNCATE ON public.idr_packages
        FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a15_package_history();
        CREATE TRIGGER trg_protect_a15_package_signoffs
        BEFORE UPDATE OR DELETE OR TRUNCATE ON public.idr_package_signoffs
        FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a15_package_history();
        REVOKE ALL ON TABLE public.idr_packages, public.idr_package_signoffs FROM PUBLIC;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'healthcare_app') THEN
                REVOKE ALL ON TABLE public.idr_packages, public.idr_package_signoffs FROM healthcare_app;
            END IF;
        END;
        $$;
        INSERT INTO public.app_permission (code, description)
        VALUES ('idr:review', 'Review and approve exact A15 IDR package versions');
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.idr_packages, public.idr_package_signoffs IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.idr_packages) THEN
                RAISE EXCEPTION 'Archive A15 package history before downgrading';
            END IF;
        END;
        $$;
    """)
    op.execute("DELETE FROM public.app_permission WHERE code = 'idr:review'")
    op.drop_table("idr_package_signoffs", schema="public")
    op.drop_table("idr_packages", schema="public")
    op.execute("DROP FUNCTION public.fn_protect_a15_package_history()")
