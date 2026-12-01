"""Add only scoped PY-08 storage and its own immutability/locking hooks."""
from alembic import op
import sqlalchemy as sa

revision = "20261125_01_py08_storage"
down_revision = None
branch_labels = None
depends_on = None

TABLES = ("py08_access_grants", "py08_assessments", "py08_deadline_results", "py08_event_snapshots",
          "py08_assessment_heads", "py08_audit_events", "py08_idempotency")
IMMUTABLE = ("py08_assessments", "py08_deadline_results", "py08_event_snapshots", "py08_audit_events")


def upgrade():
    pg = op.get_bind().dialect.name == "postgresql"
    schema = "pre_idr_payer" if pg else None
    prefix = "pre_idr_payer." if pg else ""
    parent = "public." if pg else ""
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        parents = set(inspector.get_table_names(schema="public" if pg else None))
        if not {"dispute_case", "dispute_claim", "dispute_line_item"} <= parents:
            raise RuntimeError("Existing canonical parents are required; PY-08 never creates them.")
        if set(TABLES) & set(inspector.get_table_names(schema=schema)):
            raise RuntimeError("Existing PY-08 objects require explicit migration history review.")
    if pg:
        op.execute("CREATE SCHEMA IF NOT EXISTS pre_idr_payer")

    def col(name, type_, **kwargs):
        return sa.Column(name, type_, nullable=False, **kwargs)
    def scope_columns():
        return [col("claim_id", sa.Uuid()), sa.Column("line_id", sa.Uuid()), col("cycle_id", sa.String(128)), col("scope_key", sa.String(64))]
    def scope_fks():
        return [sa.ForeignKeyConstraint(["claim_id", "dispute_id"], [parent+"dispute_claim.dispute_claim_id", parent+"dispute_claim.dispute_id"]),
                sa.ForeignKeyConstraint(["line_id", "dispute_id"], [parent+"dispute_line_item.line_item_id", parent+"dispute_line_item.dispute_id"])]
    op.create_table("py08_access_grants", col("subject_reference", sa.String(180), primary_key=True),
        col("dispute_id", sa.Uuid(), primary_key=True), col("scope_key", sa.String(64), primary_key=True),
        col("permission", sa.String(60), primary_key=True), col("claim_id", sa.Uuid()), sa.Column("line_id", sa.Uuid()),
        col("cycle_id", sa.String(128)), col("role", sa.String(40)), col("policy_reference", sa.String(180)),
        col("valid_until", sa.DateTime(timezone=True)), col("active", sa.Boolean()),
        sa.ForeignKeyConstraint(["dispute_id"], [parent+"dispute_case.dispute_id"]), *scope_fks(), schema=schema)
    op.create_table("py08_assessments", col("id", sa.Uuid(), primary_key=True), col("dispute_id", sa.Uuid()),
        *scope_columns(), col("actor_reference", sa.String(180)), col("created_at", sa.DateTime(timezone=True)),
        sa.Column("governing_timezone", sa.String(100)), col("assessment_digest", sa.String(64)),
        col("response_snapshot", sa.Text()), col("governance_snapshot", sa.Text()),
        sa.ForeignKeyConstraint(["dispute_id"], [parent+"dispute_case.dispute_id"]), *scope_fks(),
        sa.UniqueConstraint("id", "dispute_id", "scope_key", name="uq_py08_assessment_scope"), schema=schema)
    op.create_table("py08_deadline_results", col("id", sa.Uuid(), primary_key=True), col("assessment_id", sa.Uuid()),
        sa.Column("rule_id", sa.String(180)), sa.Column("milestone_id", sa.String(180)), sa.Column("due_date", sa.Date()),
        col("lifecycle_status", sa.String(20)), col("payload_snapshot", sa.Text()), col("payload_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix+"py08_assessments.id"]), schema=schema)
    op.create_table("py08_event_snapshots", col("assessment_id", sa.Uuid(), primary_key=True),
        col("preparation_snapshot", sa.Text()), col("lifecycle_snapshot", sa.Text()), col("payload_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix+"py08_assessments.id"]), schema=schema)
    op.create_table("py08_assessment_heads", col("id", sa.Uuid(), primary_key=True), col("dispute_id", sa.Uuid()),
        col("scope_key", sa.String(64)), col("assessment_id", sa.Uuid()), col("assessment_digest", sa.String(64)), col("revision", sa.Integer()),
        sa.ForeignKeyConstraint(["dispute_id"], [parent+"dispute_case.dispute_id"]),
        sa.ForeignKeyConstraint(["assessment_id", "dispute_id", "scope_key"],
            [prefix+"py08_assessments.id", prefix+"py08_assessments.dispute_id", prefix+"py08_assessments.scope_key"]),
        sa.UniqueConstraint("dispute_id", "scope_key", name="uq_py08_head_scope"), schema=schema)
    op.create_table("py08_audit_events", col("id", sa.Uuid(), primary_key=True), col("assessment_id", sa.Uuid()),
        col("actor_reference", sa.String(180)), col("operation", sa.String(60)), col("occurred_at", sa.DateTime(timezone=True)),
        col("payload_snapshot", sa.Text()), col("payload_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix+"py08_assessments.id"]), schema=schema)
    op.create_table("py08_idempotency", col("actor_reference", sa.String(180), primary_key=True),
        col("operation", sa.String(60), primary_key=True), col("request_key", sa.String(128), primary_key=True),
        col("dispute_id", sa.Uuid()), col("scope_key", sa.String(64)), col("request_digest", sa.String(64)),
        sa.Column("response_snapshot", sa.Text()), sa.ForeignKeyConstraint(["dispute_id"], [parent+"dispute_case.dispute_id"]), schema=schema)
    op.create_index("ix_py08_assessment_scope", "py08_assessments", ["dispute_id", "scope_key"], schema=schema)
    op.create_index("ix_py08_result_assessment", "py08_deadline_results", ["assessment_id"], schema=schema)
    if pg:
        op.execute("""CREATE FUNCTION pre_idr_payer.py08_immutable_row() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'PY08 immutable record'; END $$""")
        for table in IMMUTABLE:
            op.execute(f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON pre_idr_payer.{table} FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py08_immutable_row()")
            op.execute(f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON pre_idr_payer.{table} FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py08_immutable_row()")
        op.execute("""CREATE FUNCTION pre_idr_payer.py08_lock_grant_change() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE identifier uuid;
            BEGIN
              FOR identifier IN SELECT DISTINCT value FROM unnest(ARRAY[
                CASE WHEN TG_OP<>'INSERT' THEN OLD.dispute_id END,
                CASE WHEN TG_OP<>'DELETE' THEN NEW.dispute_id END]) value WHERE value IS NOT NULL ORDER BY value LOOP
                PERFORM pg_advisory_xact_lock(hashtextextended('py08/dispute/'||identifier::text,0));
              END LOOP;
              IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
            END $$""")
        op.execute("CREATE TRIGGER py08_access_grants_lock BEFORE INSERT OR UPDATE OR DELETE ON pre_idr_payer.py08_access_grants FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py08_lock_grant_change()")
    else:
        for table in IMMUTABLE:
            for action in ("UPDATE", "DELETE"):
                op.execute(f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'PY08 immutable record'); END")


def downgrade():
    pg = op.get_bind().dialect.name == "postgresql"
    for table in reversed(TABLES):
        op.drop_table(table, schema="pre_idr_payer" if pg else None)
    if pg:
        op.execute("DROP FUNCTION pre_idr_payer.py08_lock_grant_change()")
        op.execute("DROP FUNCTION pre_idr_payer.py08_immutable_row()")
