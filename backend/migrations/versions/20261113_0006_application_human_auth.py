"""Application human identity, permissions, refresh sessions and audit.

Revision ID: 20261113_0006
Revises: 20261112_0005
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261113_0006"
down_revision = "20261112_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The deployed application already has public.app_user (email/full_name and
    # nullable password_hash). The migration connection owns this legacy table;
    # extend it directly without replacing users or changing its owner.
    op.add_column("app_user", sa.Column("email_normalized", sa.String(320), nullable=True), schema="public")
    op.add_column("app_user", sa.Column("display_name", sa.String(200), nullable=True), schema="public")
    op.execute("""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.app_user WHERE length(btrim(email)) > 320 OR length(btrim(full_name)) > 200) THEN
        RAISE EXCEPTION 'Existing app_user email/full_name exceeds the authentication field limit';
    END IF;
    IF EXISTS (SELECT 1 FROM public.app_user GROUP BY lower(btrim(email)) HAVING count(*) > 1) THEN
        RAISE EXCEPTION 'Existing app_user emails collide after normalization';
    END IF;
END $$;
UPDATE public.app_user SET email_normalized = lower(btrim(email)), display_name = btrim(full_name);
ALTER TABLE public.app_user ALTER COLUMN email_normalized SET NOT NULL;
ALTER TABLE public.app_user ALTER COLUMN display_name SET NOT NULL;
ALTER TABLE public.app_user ADD CONSTRAINT uq_app_user_email_normalized UNIQUE (email_normalized);
ALTER TABLE public.app_user ADD CONSTRAINT chk_app_user_email_normalized CHECK (email_normalized = lower(btrim(email_normalized)));
""")
    op.create_index("idx_app_user_active", "app_user", ["is_active"], schema="public")
    op.create_table(
        "app_role",
        sa.Column("role_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("description", sa.String(255), nullable=False),
        schema="public",
    )
    op.create_table(
        "app_permission",
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("code", sa.String(100), nullable=False, unique=True),
        sa.Column("description", sa.String(255), nullable=False),
        schema="public",
    )
    op.create_table(
        "app_role_permission",
        sa.Column("role_permission_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_role.role_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_permission.permission_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("granted_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("(revoked_at IS NULL AND revoked_by_user_id IS NULL) OR revoked_at IS NOT NULL", name="chk_app_role_permission_revocation"),
        schema="public",
    )
    op.create_index("uq_app_role_permission_active", "app_role_permission", ["role_id", "permission_id"], unique=True, schema="public", postgresql_where=sa.text("revoked_at IS NULL"))
    op.create_index("idx_app_role_permission_role", "app_role_permission", ["role_id"], schema="public")
    op.create_table(
        "app_user_role",
        sa.Column("assignment_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_role.role_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("granted_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("(revoked_at IS NULL AND revoked_by_user_id IS NULL) OR revoked_at IS NOT NULL", name="chk_app_user_role_revocation"),
        schema="public",
    )
    op.create_index("uq_app_user_role_active", "app_user_role", ["user_id", "role_id"], unique=True, schema="public", postgresql_where=sa.text("revoked_at IS NULL"))
    op.create_index("idx_app_user_role_role", "app_user_role", ["role_id"], schema="public")
    op.create_table(
        "app_user_session",
        sa.Column("session_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("token_family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("refresh_token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("csrf_token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user_session.session_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        schema="public",
    )
    op.create_index("idx_app_session_family", "app_user_session", ["token_family_id"], schema="public")
    op.create_index("idx_app_session_user_expiry", "app_user_session", ["user_id", "expires_at"], schema="public")
    op.create_table(
        "app_auth_audit_event",
        sa.Column("event_id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("public.app_user_session.session_id", ondelete="RESTRICT"), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        schema="public",
    )
    op.create_index("idx_app_auth_audit_user_time", "app_auth_audit_event", ["user_id", "occurred_at"], schema="public")
    op.create_index("idx_app_auth_audit_session_time", "app_auth_audit_event", ["session_id", "occurred_at"], schema="public")

    # Role-to-permission mapping is explicit and keeps administrator rights separate.
    op.execute("""
INSERT INTO public.app_role (code, description) VALUES
 ('PROVIDER', 'Provider claim review and approval'),
 ('REMITTANCE_REVIEWER', 'Payer remittance evidence review'),
 ('ADMIN', 'Application user and role administration')
ON CONFLICT (code) DO NOTHING;
INSERT INTO public.app_permission (code, description) VALUES
 ('claim:view', 'View claims'),
 ('analysis:view', 'View claim analyses'),
 ('provider:approve_dispute', 'Approve a provider dispute'),
 ('remittance:view', 'View remittance evidence'),
 ('remittance:review', 'Review remittance evidence'),
 ('user:manage', 'Manage application users'),
 ('role:assign', 'Assign and revoke application roles')
ON CONFLICT (code) DO NOTHING;
INSERT INTO public.app_role_permission (role_id, permission_id)
SELECT r.role_id, p.permission_id FROM public.app_role r CROSS JOIN public.app_permission p
WHERE (r.code = 'PROVIDER' AND p.code IN ('claim:view', 'analysis:view', 'provider:approve_dispute'))
   OR (r.code = 'REMITTANCE_REVIEWER' AND p.code IN ('remittance:view', 'remittance:review'))
   OR (r.code = 'ADMIN' AND p.code IN ('user:manage', 'role:assign'))
ON CONFLICT DO NOTHING;
""")

    # These grants apply only to the new auth tables; existing table grants are untouched.
    op.execute("""
GRANT SELECT, INSERT ON TABLE public.app_user TO role_preidr_engine;
GRANT UPDATE (last_login_at) ON TABLE public.app_user TO role_preidr_engine;
GRANT SELECT ON TABLE public.app_role, public.app_permission, public.app_role_permission TO role_preidr_engine;
GRANT SELECT, INSERT, UPDATE (revoked_by_user_id, revoked_at) ON TABLE public.app_user_role TO role_preidr_engine;
GRANT SELECT, INSERT, UPDATE (revoked_at, replaced_by_session_id) ON TABLE public.app_user_session TO role_preidr_engine;
GRANT SELECT, INSERT ON TABLE public.app_auth_audit_event TO role_preidr_engine;
CREATE FUNCTION public.fn_prevent_app_auth_audit_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'app_auth_audit_event is append-only';
END;
$$;
CREATE TRIGGER trg_immutable_app_auth_audit_event
BEFORE UPDATE OR DELETE ON public.app_auth_audit_event
FOR EACH ROW EXECUTE FUNCTION public.fn_prevent_app_auth_audit_mutation();
""")


def downgrade() -> None:
    raise RuntimeError("Refusing to drop application identities, refresh sessions, or authentication audit history.")
