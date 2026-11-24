"""Synthetic legacy prerequisites and guarded A06 test migration helpers."""

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text

from tests.support.a02_db_bootstrap import bootstrap_legacy_app_user
from tests.support.a03_db_bootstrap import bootstrap_a03_prerequisites
from tests.support.postgres_isolation import (
    create_verified_test_engine,
    load_disposable_postgres_target,
    verify_disposable_connection,
)

BASELINE = "20261118_0017"
HEAD = "20261120_0020"

EVIDENCE_DDL = (
    """CREATE TABLE public.dispute_party (
        dispute_id uuid NOT NULL REFERENCES public.dispute_case(dispute_id),
        organization_id uuid NOT NULL REFERENCES public.organization(organization_id),
        is_active boolean NOT NULL DEFAULT true,
        PRIMARY KEY (dispute_id, organization_id)
    )""",
    """CREATE TABLE public.document (
        document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        organization_id uuid NOT NULL REFERENCES public.organization(organization_id),
        dispute_id uuid REFERENCES public.dispute_case(dispute_id),
        uploaded_by uuid REFERENCES public.app_user(user_id),
        document_type text NOT NULL,
        document_name text NOT NULL,
        storage_uri text NOT NULL,
        content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
        mime_type text NOT NULL,
        visibility text NOT NULL,
        metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at timestamptz NOT NULL DEFAULT now()
    )""",
    """CREATE INDEX ix_a06_fixture_document_org_hash
        ON public.document (organization_id, content_sha256)""",
    """CREATE TABLE public.document_version (
        document_id uuid NOT NULL REFERENCES public.document(document_id),
        version_number integer NOT NULL CHECK (version_number >= 1),
        storage_uri text NOT NULL,
        content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
        file_size_bytes bigint NOT NULL CHECK (file_size_bytes >= 0),
        mime_type text NOT NULL,
        metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
        uploaded_by_user_id uuid REFERENCES public.app_user(user_id),
        PRIMARY KEY (document_id, version_number)
    )""",
)

BASELINE_COLUMNS = {
    "organization": {"organization_id", "organization_type"},
    "patient": {"patient_id"},
    "claim_intake": {"intake_id", "provider_organization_id", "validation_result"},
    "claim_intake_line": {"intake_line_id", "intake_id"},
    "dispute_case": {"dispute_id", "organization_id"},
    "dispute_party": {"dispute_id", "organization_id", "is_active"},
    "dispute_claim": {"dispute_claim_id", "dispute_id"},
    "dispute_line_item": {"line_item_id", "dispute_claim_id"},
    "claim_adjustment": {"adjustment_id", "dispute_claim_id"},
    "app_user": {"user_id", "email_normalized", "display_name"},
    "role": {"role_id", "organization_type"},
    "user_organization": {"user_id", "organization_id", "organization_type"},
    "document": {"document_id", "organization_id", "dispute_id", "content_sha256"},
    "document_version": {"document_id", "version_number", "metadata", "content_sha256"},
    "canonical_claim": {"canonical_claim_id", "registration_version", "resource_version"},
    "canonical_claim_analysis": {"analysis_id", "source_snapshot_hash"},
    "claim_analysis": {"analysis_id"},
    "claim_line_analysis": {"analysis_id"},
    "contractual_benchmark": {"benchmark_id"},
    "underpayment_finding": {"assessment_id"},
    "app_role": {"role_id"},
    "app_permission": {"permission_id"},
    "app_role_permission": {"role_id", "permission_id"},
    "app_user_role": {"user_id", "role_id"},
    "app_user_session": {"token_family_id"},
    "app_auth_audit_event": {"resource_type"},
    "provider_preidr_remittance_adjudication": {"record_id"},
    "underpayment_assessment": {"analysis_kind", "canonical_analysis_id"},
}


def assert_catalog(connection, revision):
    """Require migrated schema and the A06 fixture's legacy dependencies."""
    current = MigrationContext.configure(connection).get_current_revision()
    if current != revision:
        raise RuntimeError(f"A06 requires revision {revision}, found {current!r}.")
    inspector = inspect(connection)
    required = dict(BASELINE_COLUMNS)
    if revision == HEAD:
        required.update({
            "a06_deadline_event": {"event_id", "prior_dispute_key", "prior_dispute_facts", "relief_facts"},
            "a06_deadline_assessment": {"assessment_id", "input_hash", "inputs", "result"},
        })
    tables = set(inspector.get_table_names(schema="public"))
    if required.keys() - tables:
        raise RuntimeError(f"Missing A06 prerequisite tables: {sorted(required.keys() - tables)}")
    for table, columns in required.items():
        actual = {column["name"] for column in inspector.get_columns(table, schema="public")}
        if columns - actual:
            raise RuntimeError(f"Incomplete A06 test table {table}: {sorted(columns - actual)}")

    required_triggers = {
        "canonical_claim": {"trg_immutable_canonical_claim", "trg_validate_canonical_revision"},
        "claim_intake": {"trg_protect_a01_source_evidence"},
    }
    if revision == HEAD:
        required_triggers.update({
            "a06_deadline_assessment": {"reject_a06_assessment_mutation"},
            "a06_deadline_event": {"reject_a06_event_mutation"},
        })
    for table, names in required_triggers.items():
        enabled = set(connection.scalars(text("""
            SELECT t.tgname FROM pg_catalog.pg_trigger t
            JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = :table
              AND NOT t.tgisinternal AND t.tgenabled IN ('O', 'A')
        """), {"table": table}))
        if names - enabled:
            raise RuntimeError(f"Missing or disabled A06 prerequisite triggers: {sorted(names - enabled)}")


def migrate_verified_a06(connection, revision):
    """Use the supplied verified connection. Never resolve the application URL."""
    target = load_disposable_postgres_target("a06")
    verify_disposable_connection(connection, target)
    config = Config("alembic.ini")
    config.attributes["connection"] = connection
    command.upgrade(config, revision)
    assert_catalog(connection, revision)


def initialize_verified_a06_baseline():
    """Explicit provisioning entry point for a later, approved empty test target."""
    engine = create_verified_test_engine("a06")
    try:
        with engine.begin() as connection:
            verify_disposable_connection(connection, load_disposable_postgres_target("a06"))
            if inspect(connection).get_table_names(schema="public"):
                raise RuntimeError("Synthetic A06 bootstrap requires an empty public schema.")
            bootstrap_a03_prerequisites(connection)
            bootstrap_legacy_app_user(connection)
            for statement in EVIDENCE_DDL:
                connection.execute(text(statement))
            migrate_verified_a06(connection, BASELINE)
    finally:
        engine.dispose()
