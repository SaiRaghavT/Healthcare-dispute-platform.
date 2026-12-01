"""Add fifteen pre_idr_payer.py13_* operational tables; canonical public tables remain untouched."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261201_01_py13_storage"
down_revision = None
branch_labels = None
depends_on = None

TABLES = (
    "py13_access_grants",
    "py13_rule_bundles",
    "py13_release_records",
    "py13_assessments",
    "py13_scope_members",
    "py13_assessment_pins",
    "py13_handling_signals",
    "py13_evaluation_snapshots",
    "py13_assessment_heads",
    "py13_reviews",
    "py13_review_revisions",
    "py13_queue_entries",
    "py13_queue_revisions",
    "py13_audit_events",
    "py13_idempotency",
)

IMMUTABLE_TABLES = (
    "py13_rule_bundles",
    "py13_release_records",
    "py13_assessments",
    "py13_scope_members",
    "py13_assessment_pins",
    "py13_handling_signals",
    "py13_evaluation_snapshots",
    "py13_review_revisions",
    "py13_queue_revisions",
    "py13_audit_events",
    "py13_idempotency",
)


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    schema, prefix, parent = ("pre_idr_payer", "pre_idr_payer.", "public.") if pg else (None, "", "")
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        public_tables = set(inspector.get_table_names(schema="public" if pg else None))
        if not {"organization", "dispute_case", "dispute_claim", "dispute_line_item"} <= public_tables:
            raise RuntimeError("Existing canonical parent tables are required; PY-13 never creates them.")
        existing_py13 = set(TABLES) & set(inspector.get_table_names(schema=schema))
        if existing_py13:
            raise RuntimeError("Existing PY-13 tables detected; explicit migration state reconciliation required.")

    if pg:
        op.execute("CREATE SCHEMA IF NOT EXISTS pre_idr_payer")

    def c(name, type_, **kw):
        return sa.Column(name, type_, nullable=False, **kw)

    def dispute_fk():
        return sa.ForeignKeyConstraint(["dispute_id"], [parent + "dispute_case.dispute_id"])

    def org_fk():
        return sa.ForeignKeyConstraint(["payer_organization_id"], [parent + "organization.organization_id"])

    def member_fks():
        return [
            sa.ForeignKeyConstraint(
                ["claim_id", "dispute_id"],
                [parent + "dispute_claim.dispute_claim_id", parent + "dispute_claim.dispute_id"],
            ),
            sa.ForeignKeyConstraint(
                ["line_id", "dispute_id"],
                [parent + "dispute_line_item.line_item_id", parent + "dispute_line_item.dispute_id"],
            ),
        ]

    def assessment_scope_fk():
        return sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [prefix + "py13_assessments.id", prefix + "py13_assessments.dispute_id", prefix + "py13_assessments.scope_key"],
        )

    op.create_table(
        "py13_access_grants",
        c("subject_reference", sa.String(180), primary_key=True),
        c("dispute_id", sa.Uuid(), primary_key=True),
        c("payer_organization_id", sa.Uuid()),
        c("member_key", sa.String(64), primary_key=True),
        c("permission", sa.String(60), primary_key=True),
        c("claim_id", sa.Uuid()),
        sa.Column("line_id", sa.Uuid(), nullable=True),
        sa.Column("cycle_id", sa.String(256), nullable=True),
        c("role", sa.String(40)),
        c("policy_reference", sa.String(180)),
        c("valid_until", sa.DateTime(timezone=True)),
        c("active", sa.Boolean()),
        dispute_fk(),
        org_fk(),
        *member_fks(),
        schema=schema,
    )
    op.create_index("ix_py13_grants_org_dispute", "py13_access_grants", ["payer_organization_id", "dispute_id", "active"], schema=schema)

    op.create_table(
        "py13_rule_bundles",
        c("id", sa.Uuid(), primary_key=True),
        c("bundle_id", sa.String(128)),
        c("version", sa.String(64)),
        c("bundle_digest", sa.String(64)),
        c("state", sa.String(32)),
        c("jurisdiction", sa.String(8)),
        c("registry_version", sa.String(128)),
        c("registry_digest", sa.String(64)),
        c("owner_reference", sa.String(180)),
        sa.Column("approver_reference", sa.String(180), nullable=True),
        sa.Column("approval_reference", sa.String(180), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        c("bundle_snapshot", sa.Text()),
        c("source_hashes_snapshot", sa.Text()),
        c("recorded_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("bundle_id", "version", "state", "registry_digest", name="uq_py13_bundle_version_state"),
        sa.UniqueConstraint("bundle_digest", name="uq_py13_bundle_digest"),
        schema=schema,
    )
    op.create_index("ix_py13_rule_bundles_lookup", "py13_rule_bundles", ["bundle_id", "version", "state"], schema=schema)

    op.create_table(
        "py13_release_records",
        c("id", sa.Uuid(), primary_key=True),
        c("bundle_record_id", sa.Uuid()),
        c("bundle_id", sa.String(128)),
        c("version", sa.String(64)),
        c("bundle_digest", sa.String(64)),
        c("released_by_reference", sa.String(180)),
        c("release_reference", sa.String(180)),
        c("released_at", sa.DateTime(timezone=True)),
        c("release_snapshot", sa.Text()),
        c("release_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["bundle_record_id"], [prefix + "py13_rule_bundles.id"]),
        sa.UniqueConstraint("bundle_id", "version", "bundle_digest", name="uq_py13_release_bundle_digest"),
        sa.UniqueConstraint("release_digest", name="uq_py13_release_digest"),
        schema=schema,
    )

    op.create_table(
        "py13_assessments",
        c("id", sa.Uuid(), primary_key=True),
        c("dispute_id", sa.Uuid()),
        c("payer_organization_id", sa.Uuid()),
        c("scope_key", sa.String(64)),
        c("revision", sa.Integer()),
        c("actor_reference", sa.String(180)),
        c("created_at", sa.DateTime(timezone=True)),
        c("selection_status", sa.String(20)),
        c("priority_status", sa.String(24)),
        sa.Column("priority", sa.String(16), nullable=True),
        c("tier_status", sa.String(20)),
        sa.Column("handling_tier", sa.String(16), nullable=True),
        c("escalation_required", sa.Boolean()),
        c("human_review_required", sa.Boolean()),
        c("assessment_digest", sa.String(64)),
        c("response_snapshot", sa.Text()),
        c("explanation_snapshot", sa.Text()),
        c("runtime_digest", sa.String(64)),
        c("canonical_digest", sa.String(64)),
        c("upstream_digest", sa.String(64)),
        sa.Column("bundle_id", sa.String(128), nullable=True),
        sa.Column("bundle_version", sa.String(64), nullable=True),
        sa.Column("bundle_digest", sa.String(64), nullable=True),
        sa.Column("release_record_id", sa.Uuid(), nullable=True),
        c("evidence_snapshot", sa.Text()),
        dispute_fk(),
        org_fk(),
        sa.ForeignKeyConstraint(["release_record_id"], [prefix + "py13_release_records.id"]),
        sa.UniqueConstraint("id", "dispute_id", "scope_key", name="uq_py13_assessment_scope"),
        sa.UniqueConstraint("dispute_id", "scope_key", "revision", name="uq_py13_assessment_scope_revision"),
        sa.CheckConstraint("revision > 0", name="ck_py13_assessment_revision"),
        sa.CheckConstraint("priority IS NULL OR priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')", name="ck_py13_assessment_priority"),
        sa.CheckConstraint("handling_tier IS NULL OR handling_tier IN ('TIER_1', 'TIER_2', 'TIER_3')", name="ck_py13_assessment_tier"),
        schema=schema,
    )
    op.create_index("ix_py13_assessment_scope", "py13_assessments", ["dispute_id", "scope_key", "created_at"], schema=schema)
    op.create_index("ix_py13_assessment_org", "py13_assessments", ["payer_organization_id", "dispute_id"], schema=schema)

    op.create_table(
        "py13_scope_members",
        c("assessment_id", sa.Uuid(), primary_key=True),
        c("member_key", sa.String(64), primary_key=True),
        c("dispute_id", sa.Uuid()),
        c("scope_key", sa.String(64)),
        c("claim_id", sa.Uuid()),
        sa.Column("line_id", sa.Uuid(), nullable=True),
        sa.Column("cycle_id", sa.String(256), nullable=True),
        assessment_scope_fk(),
        *member_fks(),
        schema=schema,
    )

    op.create_table(
        "py13_assessment_pins",
        c("id", sa.Uuid(), primary_key=True),
        c("assessment_id", sa.Uuid()),
        c("source_agent", sa.String(20)),
        c("contract_version", sa.String(64)),
        c("upstream_assessment_id", sa.String(256)),
        c("payload_digest", sa.String(64)),
        c("snapshot_digest", sa.String(64)),
        c("versions_snapshot", sa.Text()),
        c("valid_until", sa.DateTime(timezone=True)),
        c("pin_snapshot", sa.Text()),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix + "py13_assessments.id"]),
        schema=schema,
    )
    op.create_index("ix_py13_pins_assessment_source", "py13_assessment_pins", ["assessment_id", "source_agent"], schema=schema)

    op.create_table(
        "py13_handling_signals",
        c("id", sa.Uuid(), primary_key=True),
        c("assessment_id", sa.Uuid()),
        c("factor", sa.String(24)),
        c("availability", sa.String(16)),
        sa.Column("value", sa.String(256), nullable=True),
        c("source_reference", sa.String(256)),
        c("evidence_references_snapshot", sa.Text()),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        c("signal_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix + "py13_assessments.id"]),
        sa.UniqueConstraint("assessment_id", "factor", name="uq_py13_signal_assessment_factor"),
        schema=schema,
    )

    op.create_table(
        "py13_evaluation_snapshots",
        c("assessment_id", sa.Uuid(), primary_key=True),
        c("evaluation_at", sa.DateTime(timezone=True)),
        c("selection_status", sa.String(20)),
        c("tier_status", sa.String(20)),
        sa.Column("selected_handling_tier", sa.String(16), nullable=True),
        c("audit_digest", sa.String(64)),
        c("input_digest", sa.String(64)),
        c("registry_digest", sa.String(64)),
        c("policy_digest", sa.String(64)),
        c("canonical_digest", sa.String(64)),
        c("upstream_digest", sa.String(64)),
        sa.Column("selected_bundle_digest", sa.String(64), nullable=True),
        c("handling_inputs_digest", sa.String(64)),
        c("explanation_digest", sa.String(64)),
        sa.Column("scoped_result_digest", sa.String(64), nullable=True),
        c("result_digest", sa.String(64)),
        c("audit_snapshot", sa.Text()),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix + "py13_assessments.id"]),
        sa.UniqueConstraint("audit_digest", name="uq_py13_eval_audit_digest"),
        schema=schema,
    )

    op.create_table(
        "py13_assessment_heads",
        c("dispute_id", sa.Uuid(), primary_key=True),
        c("scope_key", sa.String(64), primary_key=True),
        c("payer_organization_id", sa.Uuid()),
        c("assessment_id", sa.Uuid()),
        c("assessment_digest", sa.String(64)),
        c("revision", sa.Integer()),
        org_fk(),
        assessment_scope_fk(),
        sa.CheckConstraint("revision > 0", name="ck_py13_head_revision"),
        schema=schema,
    )

    op.create_table(
        "py13_reviews",
        c("id", sa.Uuid(), primary_key=True),
        c("assessment_id", sa.Uuid()),
        c("dispute_id", sa.Uuid()),
        c("payer_organization_id", sa.Uuid()),
        c("scope_key", sa.String(64)),
        c("assessment_digest", sa.String(64)),
        c("assessment_actor_reference", sa.String(180)),
        c("revision", sa.Integer()),
        c("state", sa.String(32)),
        c("package_digest", sa.String(64)),
        org_fk(),
        assessment_scope_fk(),
        sa.UniqueConstraint("assessment_id", name="uq_py13_review_assessment"),
        sa.CheckConstraint("revision >= 0", name="ck_py13_review_revision"),
        sa.CheckConstraint("state IN ('NOT_REQUIRED', 'PENDING', 'IN_REVIEW', 'COMPLETED', 'REJECTED')", name="ck_py13_review_state"),
        schema=schema,
    )

    op.create_table(
        "py13_review_revisions",
        c("review_id", sa.Uuid(), primary_key=True),
        c("revision", sa.Integer(), primary_key=True),
        c("actor_reference", sa.String(180)),
        c("occurred_at", sa.DateTime(timezone=True)),
        c("state", sa.String(32)),
        c("package_snapshot", sa.Text()),
        c("package_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["review_id"], [prefix + "py13_reviews.id"]),
        sa.CheckConstraint("revision >= 0", name="ck_py13_review_rev_nonnegative"),
        sa.CheckConstraint("state IN ('NOT_REQUIRED', 'PENDING', 'IN_REVIEW', 'COMPLETED', 'REJECTED')", name="ck_py13_review_rev_state"),
        schema=schema,
    )

    op.create_table(
        "py13_queue_entries",
        c("id", sa.Uuid(), primary_key=True),
        c("assessment_id", sa.Uuid()),
        c("dispute_id", sa.Uuid()),
        c("payer_organization_id", sa.Uuid()),
        c("scope_key", sa.String(64)),
        c("assessment_digest", sa.String(64)),
        c("revision", sa.Integer()),
        c("queue_type", sa.String(24)),
        c("queue_state", sa.String(24)),
        sa.Column("assigned_to_reference", sa.String(180), nullable=True),
        sa.Column("priority", sa.String(16), nullable=True),
        sa.Column("handling_tier", sa.String(16), nullable=True),
        c("escalation_required", sa.Boolean()),
        c("human_review_required", sa.Boolean()),
        c("package_digest", sa.String(64)),
        org_fk(),
        assessment_scope_fk(),
        sa.UniqueConstraint("assessment_id", name="uq_py13_queue_assessment"),
        sa.CheckConstraint("revision >= 0", name="ck_py13_queue_revision"),
        sa.CheckConstraint("queue_type IN ('STANDARD', 'ESCALATION', 'HUMAN_REVIEW')", name="ck_py13_queue_type"),
        sa.CheckConstraint("queue_state IN ('UNASSIGNED', 'ASSIGNED', 'ESCALATED', 'IN_REVIEW', 'COMPLETED', 'CLOSED')", name="ck_py13_queue_state"),
        sa.CheckConstraint("priority IS NULL OR priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')", name="ck_py13_queue_priority"),
        sa.CheckConstraint("handling_tier IS NULL OR handling_tier IN ('TIER_1', 'TIER_2', 'TIER_3')", name="ck_py13_queue_tier"),
        schema=schema,
    )
    op.create_index("ix_py13_queue_lookup", "py13_queue_entries", ["payer_organization_id", "dispute_id", "queue_type", "queue_state"], schema=schema)
    op.create_index("ix_py13_queue_assignee", "py13_queue_entries", ["assigned_to_reference", "queue_state"], schema=schema)

    op.create_table(
        "py13_queue_revisions",
        c("queue_entry_id", sa.Uuid(), primary_key=True),
        c("revision", sa.Integer(), primary_key=True),
        c("actor_reference", sa.String(180)),
        sa.Column("assigned_to_reference", sa.String(180), nullable=True),
        c("occurred_at", sa.DateTime(timezone=True)),
        c("queue_state", sa.String(24)),
        c("package_snapshot", sa.Text()),
        c("package_digest", sa.String(64)),
        sa.ForeignKeyConstraint(["queue_entry_id"], [prefix + "py13_queue_entries.id"]),
        sa.CheckConstraint("revision >= 0", name="ck_py13_queue_rev_nonnegative"),
        sa.CheckConstraint("queue_state IN ('UNASSIGNED', 'ASSIGNED', 'ESCALATED', 'IN_REVIEW', 'COMPLETED', 'CLOSED')", name="ck_py13_queue_rev_state"),
        schema=schema,
    )

    op.create_table(
        "py13_audit_events",
        c("id", sa.Uuid(), primary_key=True),
        c("dispute_id", sa.Uuid()),
        sa.Column("assessment_id", sa.Uuid(), nullable=True),
        sa.Column("review_id", sa.Uuid(), nullable=True),
        sa.Column("queue_entry_id", sa.Uuid(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=True),
        c("actor_reference", sa.String(180)),
        c("operation", sa.String(60)),
        c("occurred_at", sa.DateTime(timezone=True)),
        c("payload_snapshot", sa.Text()),
        c("payload_digest", sa.String(64)),
        dispute_fk(),
        sa.ForeignKeyConstraint(["assessment_id"], [prefix + "py13_assessments.id"]),
        sa.ForeignKeyConstraint(["review_id"], [prefix + "py13_reviews.id"]),
        sa.ForeignKeyConstraint(["queue_entry_id"], [prefix + "py13_queue_entries.id"]),
        sa.UniqueConstraint("review_id", "revision", name="uq_py13_audit_review_revision"),
        sa.UniqueConstraint("queue_entry_id", "revision", name="uq_py13_audit_queue_revision"),
        sa.CheckConstraint(
            "assessment_id IS NOT NULL OR (operation LIKE 'grant.%' AND review_id IS NULL AND queue_entry_id IS NULL AND revision IS NULL)",
            name="ck_py13_audit_assessment_or_grant",
        ),
        schema=schema,
    )
    op.create_index("ix_py13_audit_dispute_time", "py13_audit_events", ["dispute_id", "occurred_at"], schema=schema)

    op.create_table(
        "py13_idempotency",
        c("actor_reference", sa.String(180), primary_key=True),
        c("operation", sa.String(60), primary_key=True),
        c("request_key", sa.String(128), primary_key=True),
        c("dispute_id", sa.Uuid()),
        c("request_digest", sa.String(64)),
        sa.Column("response_snapshot", sa.Text(), nullable=True),
        c("created_at", sa.DateTime(timezone=True)),
        dispute_fk(),
        schema=schema,
    )

    if pg:
        op.execute(
            """CREATE FUNCTION pre_idr_payer.py13_validate_payer_ownership() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM public.dispute_case d
                WHERE d.dispute_id = NEW.dispute_id
                  AND d.organization_id = NEW.payer_organization_id
                  AND d.workflow_side = 'PAYER'
                  AND d.organization_type = 'PAYER'
              ) THEN
                RAISE EXCEPTION 'PY13 canonical payer ownership mismatch';
              END IF;
              RETURN NEW;
            END $$"""
        )
        for table in ("py13_access_grants", "py13_assessments"):
            op.execute(
                f"CREATE TRIGGER {table}_payer_owner BEFORE INSERT OR UPDATE ON pre_idr_payer.{table} "
                f"FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py13_validate_payer_ownership()"
            )

        op.execute(
            """CREATE FUNCTION pre_idr_payer.py13_validate_member() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM public.dispute_claim c
                WHERE c.dispute_claim_id = NEW.claim_id AND c.dispute_id = NEW.dispute_id
              ) THEN
                RAISE EXCEPTION 'PY13 canonical claim ownership mismatch';
              END IF;
              IF NEW.line_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.dispute_line_item l
                WHERE l.line_item_id = NEW.line_id AND l.dispute_claim_id = NEW.claim_id AND l.dispute_id = NEW.dispute_id
              ) THEN
                RAISE EXCEPTION 'PY13 canonical line ownership mismatch';
              END IF;
              RETURN NEW;
            END $$"""
        )
        for table in ("py13_access_grants", "py13_scope_members"):
            op.execute(
                f"CREATE TRIGGER {table}_member_owner BEFORE INSERT OR UPDATE ON pre_idr_payer.{table} "
                f"FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py13_validate_member()"
            )

        op.execute(
            """CREATE FUNCTION pre_idr_payer.py13_immutable_row() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'PY13 immutable record'; END $$"""
        )
        for table in IMMUTABLE_TABLES:
            op.execute(
                f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON pre_idr_payer.{table} "
                f"FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py13_immutable_row()"
            )
            op.execute(
                f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON pre_idr_payer.{table} "
                f"FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py13_immutable_row()"
            )

        op.execute(
            """CREATE FUNCTION pre_idr_payer.py13_lock_grant_change() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE identifier uuid;
            BEGIN
              FOR identifier IN SELECT DISTINCT value FROM unnest(ARRAY[
                CASE WHEN TG_OP <> 'INSERT' THEN OLD.dispute_id END,
                CASE WHEN TG_OP <> 'DELETE' THEN NEW.dispute_id END
              ]) value WHERE value IS NOT NULL ORDER BY value LOOP
                PERFORM pg_advisory_xact_lock(hashtextextended('py13/dispute/' || identifier::text, 0));
              END LOOP;
              IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
              RETURN NEW;
            END $$"""
        )
        op.execute(
            "CREATE TRIGGER py13_access_grants_lock BEFORE INSERT OR UPDATE OR DELETE ON pre_idr_payer.py13_access_grants "
            "FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py13_lock_grant_change()"
        )
        op.execute(
            """CREATE FUNCTION pre_idr_payer.py13_no_grant_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'PY13 grants must be revoked under dispute locks'; END $$"""
        )
        op.execute(
            "CREATE TRIGGER py13_access_grants_no_truncate BEFORE TRUNCATE ON pre_idr_payer.py13_access_grants "
            "FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py13_no_grant_truncate()"
        )
        op.execute(
            """CREATE FUNCTION pre_idr_payer.py13_audit_grant_change() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE before_row jsonb; after_row jsonb; target jsonb; payload text; action text; recorded_at timestamptz := clock_timestamp();
            BEGIN
              before_row := CASE WHEN TG_OP='INSERT' THEN NULL ELSE to_jsonb(OLD) END;
              after_row := CASE WHEN TG_OP='DELETE' THEN NULL ELSE to_jsonb(NEW) END;
              target := COALESCE(after_row,before_row);
              action := CASE WHEN TG_OP='INSERT' THEN 'create' WHEN TG_OP='DELETE' THEN 'delete'
                WHEN OLD.active AND NOT NEW.active THEN 'revoke' ELSE 'modify' END;
              payload := jsonb_build_object('format','py13-grant-db-v1','database_actor',session_user::text,
                'action',action,'occurred_at',recorded_at,'before',before_row,'after',after_row)::text;
              INSERT INTO pre_idr_payer.py13_audit_events(id,dispute_id,assessment_id,review_id,queue_entry_id,revision,
                actor_reference,operation,occurred_at,payload_snapshot,payload_digest)
              VALUES(gen_random_uuid(),(target->>'dispute_id')::uuid,NULL,NULL,NULL,NULL,session_user::text,
                'grant.database_'||action,recorded_at,payload,encode(sha256(convert_to(payload,'UTF8')),'hex'));
              IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
            END $$"""
        )
        op.execute(
            "CREATE TRIGGER py13_access_grants_audit AFTER INSERT OR UPDATE OR DELETE ON pre_idr_payer.py13_access_grants "
            "FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py13_audit_grant_change()"
        )

        for table in TABLES:
            op.execute(f"REVOKE ALL ON pre_idr_payer.{table} FROM PUBLIC")
        op.execute(
            """DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'py13_runtime') THEN
                GRANT USAGE ON SCHEMA pre_idr_payer TO py13_runtime;
                GRANT SELECT ON pre_idr_payer.py13_access_grants TO py13_runtime;
                GRANT SELECT, INSERT, UPDATE ON pre_idr_payer.py13_assessment_heads, pre_idr_payer.py13_reviews, pre_idr_payer.py13_queue_entries TO py13_runtime;
                GRANT SELECT, INSERT ON pre_idr_payer.py13_rule_bundles, pre_idr_payer.py13_release_records,
                  pre_idr_payer.py13_assessments, pre_idr_payer.py13_scope_members, pre_idr_payer.py13_assessment_pins,
                  pre_idr_payer.py13_handling_signals, pre_idr_payer.py13_evaluation_snapshots,
                  pre_idr_payer.py13_review_revisions, pre_idr_payer.py13_queue_revisions,
                  pre_idr_payer.py13_audit_events, pre_idr_payer.py13_idempotency TO py13_runtime;
              END IF;
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'py13_grant_admin') THEN
                GRANT USAGE ON SCHEMA pre_idr_payer TO py13_grant_admin;
                GRANT SELECT, INSERT, UPDATE, DELETE ON pre_idr_payer.py13_access_grants TO py13_grant_admin;
                GRANT SELECT, INSERT ON pre_idr_payer.py13_audit_events TO py13_grant_admin;
              END IF;
            END $$"""
        )
    else:
        columns = (
            "subject_reference",
            "dispute_id",
            "payer_organization_id",
            "member_key",
            "permission",
            "claim_id",
            "line_id",
            "cycle_id",
            "role",
            "policy_reference",
            "valid_until",
            "active",
        )

        def grant_json(prefix):
            return "json_object(" + ",".join("'" + name + "'," + prefix + "." + name for name in columns) + ")"

        for operation in ("INSERT", "UPDATE", "DELETE"):
            before = "NULL" if operation == "INSERT" else grant_json("OLD")
            after = "NULL" if operation == "DELETE" else grant_json("NEW")
            target = "OLD" if operation == "DELETE" else "NEW"
            action = (
                "'create'"
                if operation == "INSERT"
                else "'delete'"
                if operation == "DELETE"
                else "CASE WHEN OLD.active AND NOT NEW.active THEN 'revoke' ELSE 'modify' END"
            )
            timestamp = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
            payload = (
                f"json_object('format','py13-grant-db-v1','database_actor','sqlite-test-connection',"
                f"'action',{action},'occurred_at',{timestamp},'before',{before},'after',{after})"
            )
            op.execute(
                f"""CREATE TRIGGER py13_access_grants_audit_{operation.lower()} AFTER {operation} ON py13_access_grants
                BEGIN INSERT INTO py13_audit_events(id,dispute_id,assessment_id,review_id,queue_entry_id,revision,actor_reference,
                  operation,occurred_at,payload_snapshot,payload_digest)
                VALUES(py13_audit_uuid(),{target}.dispute_id,NULL,NULL,NULL,NULL,'sqlite-test-connection',
                  'grant.database_'||({action}),{timestamp},{payload},py13_sha256({payload})); END"""
            )
        for table in ("py13_access_grants", "py13_assessments"):
            for action in ("INSERT", "UPDATE"):
                op.execute(
                    f"""CREATE TRIGGER {table}_payer_{action.lower()} BEFORE {action} ON {table}
                    WHEN NOT EXISTS (
                      SELECT 1 FROM dispute_case d
                      WHERE d.dispute_id = NEW.dispute_id
                        AND d.organization_id = NEW.payer_organization_id
                        AND d.workflow_side = 'PAYER'
                        AND d.organization_type = 'PAYER'
                    )
                    BEGIN SELECT RAISE(ABORT, 'PY13 canonical payer ownership mismatch'); END"""
                )
        for table in ("py13_access_grants", "py13_scope_members"):
            for action in ("INSERT", "UPDATE"):
                op.execute(
                    f"""CREATE TRIGGER {table}_member_{action.lower()} BEFORE {action} ON {table}
                    WHEN NOT EXISTS (
                      SELECT 1 FROM dispute_claim c WHERE c.dispute_claim_id = NEW.claim_id AND c.dispute_id = NEW.dispute_id
                    ) OR (NEW.line_id IS NOT NULL AND NOT EXISTS (
                      SELECT 1 FROM dispute_line_item l WHERE l.line_item_id = NEW.line_id AND l.dispute_claim_id = NEW.claim_id AND l.dispute_id = NEW.dispute_id
                    ))
                    BEGIN SELECT RAISE(ABORT, 'PY13 canonical member ownership mismatch'); END"""
                )
        for table in IMMUTABLE_TABLES:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} "
                    f"BEGIN SELECT RAISE(ABORT, 'PY13 immutable record'); END"
                )


def downgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    schema = "pre_idr_payer" if pg else None
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        present = set(inspector.get_table_names(schema=schema))
        if not set(TABLES) <= present:
            raise RuntimeError("Unexpected PY-13 migration downgrade state; missing expected py13_* tables.")
    for table in reversed(TABLES):
        op.drop_table(table, schema=schema)
    if pg:
        op.execute("DROP FUNCTION pre_idr_payer.py13_audit_grant_change()")
        op.execute("DROP FUNCTION pre_idr_payer.py13_no_grant_truncate()")
        op.execute("DROP FUNCTION pre_idr_payer.py13_lock_grant_change()")
        op.execute("DROP FUNCTION pre_idr_payer.py13_immutable_row()")
        op.execute("DROP FUNCTION pre_idr_payer.py13_validate_member()")
        op.execute("DROP FUNCTION pre_idr_payer.py13_validate_payer_ownership()")
