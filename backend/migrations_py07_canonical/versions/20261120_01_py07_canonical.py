"""Add PY-07 snapshots, ACLs, review CAS, audit and idempotency storage."""
from alembic import op, context
import sqlalchemy as sa

revision = "20261120_01_py07_canonical"
down_revision = None
branch_labels = ("py07_canonical",)
depends_on = None

IMMUTABLE = ("py07_assessments", "py07_candidate_results", "py07_review_revisions", "py07_audit_events")


def _schema():
    return "pre_idr_payer" if op.get_bind().dialect.name == "postgresql" else None


def _id(name, target=None, primary=False, nullable=False):
    args = [sa.Uuid()]
    if target == "dispute_case":
        args.append(sa.ForeignKey("public.dispute_case.dispute_id" if _schema() else "dispute_case.dispute_id"))
    elif target:
        args.append(sa.ForeignKey(f"{_schema() + '.' if _schema() else ''}{target}.id"))
    return sa.Column(name, *args, primary_key=primary, nullable=nullable)


def _text(name, length=None, primary=False, nullable=False):
    return sa.Column(name, sa.String(length) if length else sa.Text(), primary_key=primary, nullable=nullable)


def upgrade():
    schema = _schema()
    if not context.is_offline_mode():
        inspector = sa.inspect(op.get_bind())
        public = "public" if schema else None
        parents = set(inspector.get_table_names(schema=public))
        if not {"dispute_case", "dispute_claim", "dispute_line_item"}.issubset(parents):
            raise RuntimeError("Canonical public dispute/claim/line parents are required; no legacy fallback.")
        owned = set(inspector.get_table_names(schema=schema))
        if owned.intersection({"py07_assessments", "py07_access_grants", "py07_reviews",
                               "py07_review_revisions", "py07_candidate_results", "py07_audit_events",
                               "py07_assessment_heads", "py07_idempotency"}):
            raise RuntimeError("Existing PY07 objects require an explicitly reviewed transition; baseline refused.")
        if "py07_alembic_version" in parents:
            ledger = "public.py07_alembic_version" if schema else "py07_alembic_version"
            if op.get_bind().execute(sa.text("SELECT count(*) FROM " + ledger)).scalar():
                raise RuntimeError("Legacy PY07 migration history exists; canonical baseline refused.")
    if schema:
        op.execute("CREATE SCHEMA IF NOT EXISTS pre_idr_payer")
    op.create_table("py07_access_grants", _text("subject_reference", 180, True),
        _id("dispute_id", "dispute_case", True), _text("permission", 60, True), _text("role", 40),
        _text("policy_reference", 180), sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False), schema=schema)
    op.create_table("py07_assessments", _id("id", primary=True), _id("dispute_id", "dispute_case"),
        _id("dispute_claim_id"), _id("line_item_id", nullable=True), _text("scope_key", 100),
        sa.ForeignKeyConstraint(["dispute_claim_id", "dispute_id"],
            [("public." if schema else "") + "dispute_claim.dispute_claim_id", ("public." if schema else "") + "dispute_claim.dispute_id"]),
        sa.ForeignKeyConstraint(["line_item_id", "dispute_id"],
            [("public." if schema else "") + "dispute_line_item.line_item_id", ("public." if schema else "") + "dispute_line_item.dispute_id"]),
        _text("actor_reference", 180), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False), _text("assessment_digest", 64),
        _text("preparation_snapshot"), _text("eligibility_snapshot"), _text("governance_snapshot"),
        _text("review_snapshot"), _text("ruleset_version", 180), schema=schema)
    op.create_index("ix_py07_assessments_dispute_id", "py07_assessments", ["dispute_id"], schema=schema)
    op.create_table("py07_candidate_results", _id("assessment_id", "py07_assessments", True),
        _text("payload_snapshot"), _text("payload_digest", 64), schema=schema)
    op.create_table("py07_assessment_heads", _id("id", primary=True), _id("dispute_id", "dispute_case"),
        _text("scope_key", 100), _id("assessment_id", "py07_assessments"), _text("assessment_digest", 64),
        sa.UniqueConstraint("dispute_id", "scope_key", name="uq_py07_head_scope"), schema=schema)
    op.create_table("py07_reviews", _id("id", primary=True), _id("assessment_id", "py07_assessments"),
        _id("dispute_id", "dispute_case"), _text("assessment_digest", 64),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False), _text("package_digest", 64), _text("state", 40), schema=schema)
    op.create_index("ix_py07_reviews_assessment_id", "py07_reviews", ["assessment_id"], schema=schema)
    op.create_index("ix_py07_reviews_dispute_id", "py07_reviews", ["dispute_id"], schema=schema)
    op.create_table("py07_review_revisions", _id("review_id", "py07_reviews", True),
        sa.Column("revision", sa.Integer(), primary_key=True), _text("package_snapshot"),
        _text("package_digest", 64), _text("actor_reference", 180),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False), schema=schema)
    op.create_table("py07_audit_events", _id("id", primary=True), _id("assessment_id", "py07_assessments"),
        _id("review_id", "py07_reviews", nullable=True), sa.Column("revision", sa.Integer(), nullable=True),
        _text("actor_reference", 180), _text("operation", 60),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        _text("payload_snapshot"), _text("payload_digest", 64),
        sa.UniqueConstraint("review_id", "revision", name="uq_py07_audit_review_revision"), schema=schema)
    op.create_table("py07_idempotency", _text("actor_reference", 180, True), _text("operation", 60, True),
        _text("request_key", 128, True), _id("dispute_id", "dispute_case"), _text("request_digest", 64),
        _text("response_snapshot", nullable=True), schema=schema)
    if schema:
        op.execute("""CREATE FUNCTION pre_idr_payer.py07_immutable_row() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'PY07 immutable record'; END; $$ LANGUAGE plpgsql""")
        for table in IMMUTABLE:
            op.execute(f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON pre_idr_payer.{table} "
                       "FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py07_immutable_row()")
    else:
        for table in IMMUTABLE:
            for action in ("UPDATE", "DELETE"):
                op.execute(f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} "
                           "BEGIN SELECT RAISE(ABORT, 'PY07 immutable record'); END")


def downgrade():
    schema = _schema()
    for table in ("py07_idempotency", "py07_audit_events", "py07_review_revisions", "py07_reviews",
                  "py07_assessment_heads", "py07_candidate_results", "py07_assessments", "py07_access_grants"):
        op.drop_table(table, schema=schema)
    if schema:
        op.execute("DROP FUNCTION pre_idr_payer.py07_immutable_row()")
