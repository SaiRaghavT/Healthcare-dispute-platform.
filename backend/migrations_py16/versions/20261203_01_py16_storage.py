"""Add PY-16 operational storage only. No canonical or existing-agent DDL."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.schema import BLANK_SCHEMA

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py16_persistence_models import IMMUTABLE_TABLES, PY16Base

revision = "20261203_01_py16_storage"
down_revision = None
branch_labels = None
depends_on = None


def tables(pg: bool):
    metadata = sa.MetaData()
    for base in (CanonicalBase, PY16Base):
        for table in base.metadata.sorted_tables:
            if pg:
                table.to_metadata(metadata)
            else:
                table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *_: BLANK_SCHEMA)
    return [t for t in metadata.sorted_tables if t.name.startswith("py16_")]


def upgrade():
    pg = op.get_bind().dialect.name == "postgresql"
    if not op.get_context().as_sql:
        existing = set(sa.inspect(op.get_bind()).get_table_names(schema="public" if pg else None))
        if not {"organization", "dispute_case", "dispute_claim", "dispute_line_item"} <= existing:
            raise RuntimeError("canonical parents required; PY-16 never creates them")
        if any(t.name in existing for t in tables(pg)):
            raise RuntimeError("existing PY-16 tables require explicit reconciliation")
    if pg:
        op.execute("CREATE SCHEMA IF NOT EXISTS pre_idr_payer")
    for table in tables(pg):
        table.create(op.get_bind())
    if pg:
        op.execute(
            """CREATE FUNCTION pre_idr_payer.py16_validate_ownership() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM public.dispute_case d
                JOIN public.organization o ON o.organization_id = d.organization_id
                WHERE d.dispute_id = NEW.dispute_id
                  AND d.organization_id = NEW.payer_organization_id
                  AND d.organization_type = 'PAYER'
                  AND d.workflow_side = 'PAYER'
                  AND o.organization_type = 'PAYER'
                  AND o.is_active IS TRUE
              ) THEN
                RAISE EXCEPTION 'PY16 payer ownership invalid';
              END IF;
              IF TG_TABLE_NAME = 'py16_access_grants' THEN
                IF NOT EXISTS (
                  SELECT 1 FROM public.dispute_claim c
                  WHERE c.dispute_claim_id = NEW.claim_id AND c.dispute_id = NEW.dispute_id
                ) OR (
                  NEW.line_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM public.dispute_line_item l
                    WHERE l.line_item_id = NEW.line_id
                      AND l.dispute_id = NEW.dispute_id
                      AND l.dispute_claim_id = NEW.claim_id
                  )
                ) THEN
                  RAISE EXCEPTION 'PY16 member ownership invalid';
                END IF;
              END IF;
              RETURN NEW;
            END $$"""
        )
        for table in ("py16_access_grants", "py16_assessments"):
            op.execute(
                f"CREATE TRIGGER {table}_ownership BEFORE INSERT OR UPDATE ON pre_idr_payer.{table} "
                "FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py16_validate_ownership()"
            )
        op.execute(
            """CREATE FUNCTION pre_idr_payer.py16_reject_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              RAISE EXCEPTION 'PY16 immutable history';
            END $$"""
        )
        for table in sorted(IMMUTABLE_TABLES):
            op.execute(
                f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON pre_idr_payer.{table} "
                "FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py16_reject_history_change()"
            )
        op.execute(
            """CREATE FUNCTION pre_idr_payer.py16_lock_grant_change() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF TG_OP = 'TRUNCATE' THEN
                RAISE EXCEPTION 'PY16 grant truncation forbidden';
              END IF;
              IF TG_OP = 'UPDATE' AND (OLD.dispute_id, OLD.subject_reference, OLD.member_key, OLD.permission) IS DISTINCT FROM
                (NEW.dispute_id, NEW.subject_reference, NEW.member_key, NEW.permission) THEN
                RAISE EXCEPTION 'PY16 grant identity immutable';
              END IF;
              IF TG_OP = 'DELETE' THEN
                PERFORM pg_advisory_xact_lock(hashtextextended('py16/dispute/' || OLD.dispute_id::text, 0));
                RETURN OLD;
              END IF;
              PERFORM pg_advisory_xact_lock(hashtextextended('py16/dispute/' || NEW.dispute_id::text, 0));
              RETURN NEW;
            END $$"""
        )
        op.execute(
            "CREATE TRIGGER py16_access_grants_lock BEFORE INSERT OR UPDATE OR DELETE ON pre_idr_payer.py16_access_grants "
            "FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py16_lock_grant_change()"
        )
        op.execute(
            "CREATE TRIGGER py16_access_grants_no_truncate BEFORE TRUNCATE ON pre_idr_payer.py16_access_grants "
            "FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py16_lock_grant_change()"
        )
    else:
        for table in ("py16_access_grants", "py16_assessments"):
            payer = (
                "NOT EXISTS (SELECT 1 FROM dispute_case d JOIN organization o ON o.organization_id = d.organization_id "
                "WHERE d.dispute_id = NEW.dispute_id AND d.organization_id = NEW.payer_organization_id "
                "AND d.organization_type = 'PAYER' AND d.workflow_side = 'PAYER' "
                "AND o.organization_type = 'PAYER' AND o.is_active = 1)"
            )
            member = (
                " OR NOT EXISTS (SELECT 1 FROM dispute_claim c WHERE c.dispute_claim_id = NEW.claim_id "
                "AND c.dispute_id = NEW.dispute_id) OR (NEW.line_id IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM dispute_line_item l WHERE l.line_item_id = NEW.line_id "
                "AND l.dispute_id = NEW.dispute_id AND l.dispute_claim_id = NEW.claim_id))"
                if table == "py16_access_grants"
                else ""
            )
            for action in ("INSERT", "UPDATE"):
                op.execute(
                    f"CREATE TRIGGER {table}_ownership_{action.lower()} BEFORE {action} ON {table} "
                    f"WHEN {payer}{member} BEGIN SELECT RAISE(ABORT, 'PY16 canonical ownership invalid'); END"
                )
        for table in sorted(IMMUTABLE_TABLES):
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'PY16 immutable history'); END"
                )

    head_guards = {
        "py16_assessment_heads": ("dispute_id", "scope_key"),
        "py16_review_packages": ("review_id", "dispute_id", "payer_organization_id", "scope_key", "assessment_id", "assessment_revision", "assessment_digest"),
        "py16_escalation_queues": ("queue_entry_id", "dispute_id", "payer_organization_id", "scope_key", "assessment_id"),
    }
    for table, columns in head_guards.items():
        prefix = "pre_idr_payer." if pg else ""
        if pg:
            predicate = " OR ".join(f"OLD.{c} IS DISTINCT FROM NEW.{c}" for c in columns)
            op.execute(
                f"CREATE FUNCTION pre_idr_payer.{table}_guard() RETURNS trigger LANGUAGE plpgsql AS $$ "
                f"BEGIN IF {predicate} THEN RAISE EXCEPTION 'PY16 head identity immutable'; END IF; RETURN NEW; END $$"
            )
            op.execute(
                f"CREATE TRIGGER {table}_guard BEFORE UPDATE ON {prefix}{table} "
                f"FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.{table}_guard()"
            )
            op.execute(
                f"CREATE TRIGGER {table}_no_delete BEFORE DELETE OR TRUNCATE ON {prefix}{table} "
                "FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py16_reject_history_change()"
            )
        else:
            predicate = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
            op.execute(
                f"CREATE TRIGGER {table}_guard BEFORE UPDATE ON {table} WHEN {predicate} "
                "BEGIN SELECT RAISE(ABORT, 'PY16 head identity immutable'); END"
            )
            op.execute(
                f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
                "BEGIN SELECT RAISE(ABORT, 'PY16 head deletion forbidden'); END"
            )


def downgrade():
    pg = op.get_bind().dialect.name == "postgresql"
    for table in reversed(tables(pg)):
        table.drop(op.get_bind())
    if pg:
        for fn in (
            "py16_escalation_queues_guard",
            "py16_review_packages_guard",
            "py16_assessment_heads_guard",
            "py16_lock_grant_change",
            "py16_reject_history_change",
            "py16_validate_ownership",
        ):
            op.execute(f"DROP FUNCTION pre_idr_payer.{fn}()")
