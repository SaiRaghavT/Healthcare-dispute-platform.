"""Append-only resource revision registrations with explicit lineage."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261117_0015"
down_revision = "20261117_0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("canonical_claim", sa.Column("registration_version", sa.Integer(), nullable=False, server_default=sa.text("1")), schema="public")
    op.add_column("canonical_claim", sa.Column("supersedes_canonical_claim_id", pg.UUID(as_uuid=True)), schema="public")
    op.add_column("canonical_claim", sa.Column("resource_version", sa.Text(), sa.Computed("normalized_claim #>> '{provenance,resource_version}'", persisted=True)), schema="public")
    op.create_foreign_key("fk_canonical_claim_previous_revision", "canonical_claim", "canonical_claim",
        ["supersedes_canonical_claim_id"], ["canonical_claim_id"], source_schema="public", referent_schema="public", ondelete="RESTRICT")
    op.drop_constraint("uq_canonical_claim_external_identity", "canonical_claim", schema="public", type_="unique")
    op.create_unique_constraint("uq_canonical_claim_registration_version", "canonical_claim",
        ["provider_organization_id", "source_system", "source_claim_id", "registration_version"], schema="public")
    op.execute("""ALTER TABLE public.canonical_claim ADD CONSTRAINT uq_canonical_claim_resource_version
        UNIQUE NULLS NOT DISTINCT (provider_organization_id,source_system,source_claim_id,resource_version)""")
    op.create_unique_constraint("uq_canonical_claim_single_successor", "canonical_claim", ["supersedes_canonical_claim_id"], schema="public")
    op.create_check_constraint("chk_canonical_claim_revision_shape", "canonical_claim",
        "(registration_version=1 AND supersedes_canonical_claim_id IS NULL) OR (registration_version>1 AND supersedes_canonical_claim_id IS NOT NULL)", schema="public")
    op.create_check_constraint("chk_canonical_claim_resource_version", "canonical_claim",
        "resource_version IS NULL OR resource_version ~ '^[A-Za-z0-9.-]{1,64}$'", schema="public")
    op.execute("""CREATE FUNCTION public.fn_validate_canonical_revision() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$
    DECLARE previous public.canonical_claim%ROWTYPE; new_version text;
    BEGIN
      IF NEW.supersedes_canonical_claim_id IS NOT NULL THEN
        SELECT * INTO previous FROM public.canonical_claim
          WHERE canonical_claim_id=NEW.supersedes_canonical_claim_id;
        new_version := NEW.normalized_claim #>> '{provenance,resource_version}';
        IF NOT FOUND OR previous.provider_organization_id IS DISTINCT FROM NEW.provider_organization_id
          OR previous.source_system IS DISTINCT FROM NEW.source_system
          OR previous.source_claim_id IS DISTINCT FROM NEW.source_claim_id
          OR NEW.registration_version <> previous.registration_version+1
          OR new_version IS NULL OR new_version IS NOT DISTINCT FROM previous.resource_version THEN
          RAISE EXCEPTION 'Invalid canonical resource revision lineage' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END; $$""")
    op.execute("""CREATE TRIGGER trg_validate_canonical_revision BEFORE INSERT ON public.canonical_claim
        FOR EACH ROW EXECUTE FUNCTION public.fn_validate_canonical_revision()""")


def downgrade():
    # Never discard a revision or silently collapse its provenance.
    raise RuntimeError("Versioned canonical history requires an explicit archival plan before downgrade")

