"""Preserve real A02 foreign keys for both legacy and independent A03 results.

Existing analysis identifiers, hashes, findings and versions are unchanged.
Downgrade deliberately refuses to discard independent assessment history.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "20261117_0016"
down_revision = "20261117_0015"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("underpayment_assessment", sa.Column("analysis_kind", sa.String(30), nullable=False, server_default=sa.text("'LEGACY'")), schema="public")
    op.add_column("underpayment_assessment", sa.Column("legacy_analysis_id", pg.UUID(as_uuid=True)), schema="public")
    op.add_column("underpayment_assessment", sa.Column("canonical_analysis_id", pg.UUID(as_uuid=True)), schema="public")
    op.execute("UPDATE public.underpayment_assessment SET legacy_analysis_id=analysis_id")
    op.drop_constraint("fk_underpayment_assessment_analysis", "underpayment_assessment", schema="public", type_="foreignkey")
    op.create_foreign_key("fk_underpayment_assessment_analysis", "underpayment_assessment", "claim_analysis", ["legacy_analysis_id"], ["analysis_id"], source_schema="public", referent_schema="public", ondelete="RESTRICT")
    op.create_foreign_key("fk_underpayment_assessment_canonical_analysis", "underpayment_assessment", "canonical_claim_analysis", ["canonical_analysis_id"], ["analysis_id"], source_schema="public", referent_schema="public", ondelete="RESTRICT")
    op.create_check_constraint("chk_underpayment_assessment_analysis_kind", "underpayment_assessment",
        "(analysis_kind='LEGACY' AND legacy_analysis_id=analysis_id AND legacy_analysis_id IS NOT NULL AND canonical_analysis_id IS NULL) OR (analysis_kind='CANONICAL_CLAIM' AND canonical_analysis_id=analysis_id AND canonical_analysis_id IS NOT NULL AND legacy_analysis_id IS NULL)", schema="public")
    op.execute("""CREATE FUNCTION public.fn_bind_underpayment_analysis() RETURNS trigger
    LANGUAGE plpgsql SET search_path=pg_catalog AS $$
    BEGIN
      IF TG_OP='UPDATE' THEN
        IF ROW(NEW.analysis_kind,NEW.analysis_id,NEW.legacy_analysis_id,NEW.canonical_analysis_id,
               NEW.analysis_version,NEW.source_snapshot_hash,NEW.provider_organization_id)
          IS DISTINCT FROM ROW(OLD.analysis_kind,OLD.analysis_id,OLD.legacy_analysis_id,OLD.canonical_analysis_id,
               OLD.analysis_version,OLD.source_snapshot_hash,OLD.provider_organization_id) THEN
          RAISE EXCEPTION 'A03 source binding is immutable' USING ERRCODE='23514';
        END IF;
      ELSIF NEW.analysis_kind='LEGACY' AND NEW.legacy_analysis_id IS NULL THEN
        -- Compatibility for existing legacy INSERT clients: keep their real FK.
        NEW.legacy_analysis_id := NEW.analysis_id;
      END IF;
      IF NEW.analysis_kind='CANONICAL_CLAIM' AND (NOT EXISTS (
        SELECT 1 FROM public.canonical_claim_analysis a JOIN public.canonical_claim c
          ON c.canonical_claim_id=a.canonical_claim_id
        WHERE a.analysis_id=NEW.canonical_analysis_id AND a.analysis_id=NEW.analysis_id
          AND a.analysis_version=NEW.analysis_version AND a.source_snapshot_hash=NEW.source_snapshot_hash
          AND c.provider_organization_id=NEW.provider_organization_id)
        OR EXISTS (SELECT 1 FROM public.claim_analysis WHERE analysis_id=NEW.analysis_id)) THEN
        RAISE EXCEPTION 'Independent A03 provenance mismatch' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END; $$""")
    op.execute("""CREATE TRIGGER trg_bind_underpayment_analysis BEFORE INSERT OR UPDATE
        ON public.underpayment_assessment FOR EACH ROW EXECUTE FUNCTION public.fn_bind_underpayment_analysis()""")


def downgrade():
    raise RuntimeError("A03 provenance history requires a reviewed archival plan before downgrade")
