"""Dispute-independent canonical registrations and A02 results.

Prepared for review only. Does not backfill, relabel or delete dispute records.
Existing dispute-linked claims/analyses and their history remain unchanged.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261117_0012"
down_revision = "20261115_0011"
branch_labels = None
depends_on = None


def upgrade():
    # An integration account may import without receiving approval authority.
    # Existing provider/admin application roles retain their import capability;
    # operators can assign import-only roles to a dedicated connector principal.
    op.execute("""INSERT INTO public.app_permission (code, description)
        VALUES ('claim:import', 'Import external claims through A01')
        ON CONFLICT (code) DO NOTHING""")
    op.execute("""INSERT INTO public.app_role_permission (role_id, permission_id)
        SELECT r.role_id, p.permission_id FROM public.app_role r
        CROSS JOIN public.app_permission p
        WHERE r.code IN ('PROVIDER', 'ADMIN') AND p.code='claim:import'
          AND NOT EXISTS (SELECT 1 FROM public.app_role_permission rp
              WHERE rp.role_id=r.role_id AND rp.permission_id=p.permission_id
                AND rp.revoked_at IS NULL)""")
    op.create_table(
        "canonical_claim",
        sa.Column("canonical_claim_id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("intake_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_organization_id", pg.UUID(as_uuid=True), sa.ForeignKey("public.organization.organization_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("registered_by_user_id", pg.UUID(as_uuid=True), sa.ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_system", sa.String(100), nullable=False),
        sa.Column("source_claim_id", sa.String(255), nullable=False),
        sa.Column("source_payload_sha256", sa.String(64), nullable=False),
        sa.Column("registration_comment", sa.Text(), nullable=True),
        sa.Column("normalized_claim", pg.JSONB(), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("intake_id", name="uq_canonical_claim_intake"),
        sa.UniqueConstraint("provider_organization_id", "source_system", "source_claim_id", name="uq_canonical_claim_external_identity"),
        sa.ForeignKeyConstraint(["intake_id", "provider_organization_id"],
                                ["public.claim_intake.intake_id", "public.claim_intake.provider_organization_id"],
                                name="fk_canonical_claim_intake_owner", ondelete="RESTRICT"),
        sa.CheckConstraint("source_payload_sha256 ~ '^[a-f0-9]{64}$'", name="chk_canonical_claim_source_hash"),
        sa.CheckConstraint("jsonb_typeof(normalized_claim) = 'object' AND COALESCE(jsonb_typeof(normalized_claim->'lines') = 'array', false) AND COALESCE(jsonb_array_length(normalized_claim->'lines'), 0) > 0", name="chk_canonical_claim_normalized_lines"),
        schema="public",
    )
    op.create_index("idx_canonical_claim_provider", "canonical_claim", ["provider_organization_id"], schema="public")
    op.create_table(
        "canonical_claim_analysis",
        sa.Column("analysis_id", pg.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("canonical_claim_id", pg.UUID(as_uuid=True), sa.ForeignKey("public.canonical_claim.canonical_claim_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("analysis_version", sa.Integer(), nullable=False),
        sa.Column("source_snapshot_hash", sa.String(64), nullable=False),
        sa.Column("result", pg.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("canonical_claim_id", "analysis_version", name="uq_canonical_claim_analysis_version"),
        sa.CheckConstraint("analysis_version >= 1", name="chk_canonical_claim_analysis_version"),
        sa.CheckConstraint("source_snapshot_hash ~ '^[a-f0-9]{64}$' AND COALESCE(result->>'source_snapshot_hash' = source_snapshot_hash, false)", name="chk_canonical_claim_analysis_hash"),
        schema="public",
    )
    op.create_index("idx_canonical_claim_analysis_claim", "canonical_claim_analysis", ["canonical_claim_id"], schema="public")
    op.execute("""CREATE FUNCTION public.fn_protect_canonical_history() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog AS $$
        BEGIN RAISE EXCEPTION 'Canonical claim and analysis history is immutable'; END; $$""")
    for table in ("canonical_claim", "canonical_claim_analysis"):
        op.execute(f"CREATE TRIGGER trg_immutable_{table} BEFORE UPDATE OR DELETE ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.fn_protect_canonical_history()")
        op.execute(f"CREATE TRIGGER trg_no_truncate_{table} BEFORE TRUNCATE ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.fn_protect_canonical_history()")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='role_preidr_engine') THEN
            GRANT SELECT, INSERT ON public.canonical_claim, public.canonical_claim_analysis TO role_preidr_engine;
        END IF;
    END $$""")


def downgrade():
    raise RuntimeError("Canonical claim history is append-only; downgrade requires an explicit archival plan.")
