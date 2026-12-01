"""Record immutable manual CRM handoffs for signed A15 versions."""

import sqlalchemy as sa
from alembic import op

revision = "20261126_0033"
down_revision = "20261126_0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idr_package_handoffs",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("released_by", sa.Uuid(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("bundle_sha256", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "package_id", "version"),
        sa.ForeignKeyConstraint(
            ["organization_id", "package_id", "version"],
            ["public.idr_package_signoffs.organization_id", "public.idr_package_signoffs.package_id", "public.idr_package_signoffs.version"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["released_by"], ["public.app_user.user_id"], ondelete="RESTRICT"),
        sa.CheckConstraint("bundle_sha256 ~ '^[a-f0-9]{64}$'", name="chk_a15_handoff_bundle_hash"),
        schema="public",
    )
    op.execute("""
        CREATE TRIGGER trg_protect_a15_package_handoffs
        BEFORE UPDATE OR DELETE OR TRUNCATE ON public.idr_package_handoffs
        FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_a15_package_history();
        REVOKE ALL ON TABLE public.idr_package_handoffs FROM PUBLIC;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'healthcare_app') THEN
                REVOKE ALL ON TABLE public.idr_package_handoffs FROM healthcare_app;
            END IF;
        END;
        $$;
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            LOCK TABLE public.idr_package_handoffs IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM public.idr_package_handoffs) THEN
                RAISE EXCEPTION 'Archive A15 handoff history before downgrading';
            END IF;
        END;
        $$;
    """)
    op.drop_table("idr_package_handoffs", schema="public")
