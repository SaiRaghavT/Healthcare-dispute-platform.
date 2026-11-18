"""Protect captured A01 source evidence, including direct SQL operations.

No data backfill, data cleanup or speculative indexes. Workflow metadata and
status remain mutable. Downgrade removes protection only; never source records.
"""
from alembic import op

revision = "20261117_0013"
down_revision = "20261117_0012"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE FUNCTION public.fn_protect_a01_source_evidence() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog AS $$
    BEGIN
      IF TG_OP = 'TRUNCATE' THEN
        IF EXISTS (SELECT 1 FROM public.claim_intake
                   WHERE validation_result ? '_a01_source') THEN
          RAISE EXCEPTION 'Captured A01 source evidence is immutable' USING ERRCODE='23514';
        END IF;
        RETURN NULL;
      END IF;
      IF OLD.validation_result ? '_a01_source' THEN
        IF TG_OP = 'DELETE' THEN
          RAISE EXCEPTION 'Captured A01 source evidence is immutable' USING ERRCODE='23514';
        END IF;
        IF OLD.validation_result->'_a01_source' IS DISTINCT FROM NEW.validation_result->'_a01_source'
           OR OLD.raw_source IS DISTINCT FROM NEW.raw_source
           OR OLD.source_system IS DISTINCT FROM NEW.source_system
           OR OLD.source_claim_id IS DISTINCT FROM NEW.source_claim_id
           OR OLD.provider_organization_id IS DISTINCT FROM NEW.provider_organization_id THEN
          RAISE EXCEPTION 'Captured A01 source evidence is immutable' USING ERRCODE='23514';
        END IF;
      END IF;
      IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
      RETURN NEW;
    END; $$""")
    op.execute("""CREATE TRIGGER trg_protect_a01_source_evidence
        BEFORE UPDATE OR DELETE ON public.claim_intake FOR EACH ROW
        EXECUTE FUNCTION public.fn_protect_a01_source_evidence()""")
    op.execute("""CREATE TRIGGER trg_no_truncate_a01_source_evidence
        BEFORE TRUNCATE ON public.claim_intake FOR EACH STATEMENT
        EXECUTE FUNCTION public.fn_protect_a01_source_evidence()""")


def downgrade():
    op.execute("DROP TRIGGER trg_no_truncate_a01_source_evidence ON public.claim_intake")
    op.execute("DROP TRIGGER trg_protect_a01_source_evidence ON public.claim_intake")
    op.execute("DROP FUNCTION public.fn_protect_a01_source_evidence()")
