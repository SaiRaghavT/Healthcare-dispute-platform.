"""Restricted A02 existing-schema tests, never a production connection helper.

All logical writes, including failure audit, are rolled back. This mode does not
test independent audit durability, real commits or concurrency. WAL, transaction
IDs, server logs and statistics can still change. No compensating cleanup exists.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sys
import threading

from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from tests.support.postgres_isolation import (
    UnsafeTestDatabaseConfiguration, load_disposable_postgres_target,
    verify_disposable_connection,
)

TEST_FILE = "tests/unit/provider_preidr/test_a02_api.py"
ACCEPTANCE_FILE = "tests/integration/provider_preidr/test_a02_postgres_acceptance.py"
TARGETS = frozenset(
    [
        TEST_FILE + "::" + name for name in (
            "test_a01_approval_to_a02_postgres_snapshot_and_a03_exact_handoff",
            "test_staged_claim_a02_eligibility_gate",
        )
    ]
    + [
        ACCEPTANCE_FILE + "::" + name for name in (
            "test_concurrent_analysis_requests_serialize_or_deduplicate",
            "test_version_history_when_payer_evidence_changes",
            "test_rollback_on_failure_preserves_state",
            "test_tenant_isolation_cross_provider_blocked",
        )
    ]
)
REVISION = "20261118_0017"
LINE_CONSTRAINT = "public.trg_enforce_completed_analysis_line_count"
# Pinned read-only catalog baseline of the reviewed disposable schema. This
# includes its intentional legacy-base differences from production ORM metadata.
# Never regenerate or accept a changed baseline automatically at test runtime.
SCHEMA_SHA256 = "9738c7eeec24ee1dc869666ebe1bc0053b00db46a7ec41edde6877519de8858f"

CATALOG_SQL = """
SELECT kind, name, definition FROM (
 SELECT 'column' kind, n.nspname||'.'||c.relname||'.'||a.attname name,
   json_build_array(format_type(a.atttypid,a.atttypmod),a.attnotnull,
     pg_get_expr(d.adbin,d.adrelid),a.attidentity,a.attgenerated)::text definition
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
 LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
 WHERE n.nspname='public' AND c.relkind IN ('r','p')
 UNION ALL SELECT 'relation',c.relname,
   json_build_array(c.relkind,c.relrowsecurity,c.relforcerowsecurity,
     pg_get_userbyid(c.relowner),c.relacl::text)::text
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
 UNION ALL SELECT 'constraint',c.relname||'.'||k.conname,
   json_build_array(pg_get_constraintdef(k.oid),k.convalidated,k.condeferrable,k.condeferred)::text
 FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
 JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
 UNION ALL SELECT 'index',indexname,indexdef FROM pg_indexes WHERE schemaname='public'
 UNION ALL SELECT 'trigger',c.relname||'.'||t.tgname,
   json_build_array(pg_get_triggerdef(t.oid),t.tgenabled)::text
 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
 JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal
 UNION ALL SELECT 'function',p.proname||'('||pg_get_function_identity_arguments(p.oid)||')',
   json_build_array(pg_get_functiondef(p.oid),pg_get_userbyid(p.proowner),p.proacl::text)::text
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname='public' AND p.prokind='f'
 UNION ALL SELECT 'policy',tablename||'.'||policyname,
   json_build_array(permissive,roles,cmd,qual,with_check)::text FROM pg_policies WHERE schemaname='public'
 UNION ALL SELECT 'rule',tablename||'.'||rulename,definition FROM pg_rules WHERE schemaname='public'
 UNION ALL SELECT 'view',viewname,definition FROM pg_views WHERE schemaname='public'
) objects ORDER BY kind COLLATE "C", name COLLATE "C", definition COLLATE "C"
"""


def fail(message):
    raise UnsafeTestDatabaseConfiguration(message)


def validate_selection(nodeids, *, worker=False, workers=0, dist="no"):
    if worker or workers not in (None, 0, "0") or dist not in (None, "no"):
        fail("Existing rollback mode prohibits parallel execution")
    if not nodeids or not set(nodeids).issubset(TARGETS):
        fail("Existing rollback mode permits only the reviewed A02 node IDs")


def repository_heads():
    """Read revision assignments only, without loading Alembic or application config."""
    import ast
    revisions, parents = set(), set()
    root = Path(__file__).resolve().parents[2] / "backend/migrations/versions"
    for path in root.glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
            if isinstance(node, ast.Assign):
                names, value = [t.id for t in node.targets if isinstance(t, ast.Name)], node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names, value = [node.target.id], node.value
            else:
                continue
            if not set(names) & {"revision", "down_revision"}:
                continue
            literal = ast.literal_eval(value)
            if "revision" in names:
                revisions.add(literal)
            elif literal:
                parents.update([literal] if isinstance(literal, str) else literal)
    return revisions - parents


def schema_digest(rows):
    payload = json.dumps([list(row) for row in rows], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def schema_manifest(connection):
    return list(connection.execute(text(CATALOG_SQL)))


def validate_schema(connection):
    if repository_heads() != {REVISION}:
        fail("Repository migration head differs from the reviewed revision")
    if list(connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars()) != [REVISION]:
        fail("Existing database migration revision mismatch")
    if schema_digest(schema_manifest(connection)) != SCHEMA_SHA256:
        fail("Existing database schema differs from the reviewed catalog baseline")
    trigger = connection.execute(text("""
        SELECT t.tgdeferrable,t.tginitdeferred,t.tgenabled,p.proname
        FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
        WHERE t.tgrelid='public.claim_analysis'::regclass
          AND t.tgname='trg_enforce_completed_analysis_line_count'
    """)).one_or_none()
    if trigger is None or tuple(trigger) != (True, True, "O", "fn_enforce_completed_analysis_line_count"):
        fail("Completed-analysis deferred line-count trigger is not deployed as reviewed")


def validate_contents(connection):
    # Reject polluted references/benchmark inputs, rather than delete or mask data.
    checks = (
        ("SELECT count(*) FROM public.app_role WHERE code='PROVIDER'", 1),
        ("SELECT count(*) FROM public.role WHERE role_name='PROVIDER_ADMIN' AND organization_type='PROVIDER'", 1),
        ("SELECT count(DISTINCT p.code) FROM public.app_role r JOIN public.app_role_permission rp USING(role_id) JOIN public.app_permission p USING(permission_id) WHERE r.code='PROVIDER' AND rp.revoked_at IS NULL AND p.code IN ('claim:view','analysis:execute','analysis:view','underpayment:execute','underpayment:view')", 5),
        ("SELECT count(*) FROM public.organization WHERE address->>'source_record_id' IN ('ORG-A02-FLOW-PROV','ORG-A02-FLOW-PAYER')", 0),
        ("SELECT count(*) FROM public.patient WHERE external_patient_id='PAT-A02-FLOW'", 0),
        ("SELECT count(*) FROM public.claim_intake WHERE source_system='A02_POSTGRES_FLOW' OR source_claim_id LIKE 'GATE-%'", 0),
        ("SELECT count(*) FROM public.claim_intake WHERE raw_source->'patient'->>'reference'='Patient/PAT-A02-FLOW'", 0),
        ("SELECT count(*) FROM public.dispute_claim WHERE raw_source->'patient'->>'reference'='Patient/PAT-A02-FLOW'", 0),
        # The gate test asserts no selected 70551 comparison cohort. The handoff
        # test uses 99213 but asserts snapshot provenance, not a cohort outcome;
        # pre-existing 99213 records are therefore valid and remain untouched.
        ("SELECT count(*) FROM public.dispute_line_item WHERE service_code='70551'", 0),
        ("SELECT count(*) FROM public.puf_benchmark_record", 0),
        ("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND backend_type='client backend'", 0),
    )
    for query, expected in checks:
        if connection.execute(text(query)).scalar_one() != expected:
            fail("Existing contents or other database clients violate the reviewed test baseline")


def fingerprint(connection, key):
    """Only keyed digests leave this function; row values are never logged."""
    catalog = schema_digest(schema_manifest(connection))
    tables = list(connection.execute(text("""
        SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename
    """)).scalars())
    if len(tables) != 35:
        fail("Expected exactly 35 reviewed public tables")
    result = {}
    quote = connection.dialect.identifier_preparer.quote
    for table in tables:
        digest = hmac.new(key, digestmod=hashlib.sha256)
        count = 0
        # Stable ordering preserves duplicate rows without exposing identifiers.
        rows = connection.execute(text(
            f'SELECT row_to_json(t)::text FROM public.{quote(table)} t '
            'ORDER BY row_to_json(t)::text COLLATE "C"'
        ))
        for row in rows:
            encoded = row[0].encode()
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
            count += 1
        result[table] = (count, digest.digest())
    return catalog, result


def validate_deferred_constraints(session):
    """Emulate commit-time checking before RELEASE SAVEPOINT; restore deferral."""
    session.flush()
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    session.execute(text(f"SET CONSTRAINTS {LINE_CONSTRAINT} DEFERRED"))


class RollbackScope:
    def __init__(self, connection, transaction):
        self.connection, self.transaction = connection, transaction
        self.sessions = []
        self.violation = False
        self.finishing = False
        self.active_session = None
        self.request_lock = threading.Lock()

    def reject(self, *args, **kwargs):
        self.violation = True
        fail("Database connection or transaction escaped the rollback scope")

    def session(self):
        owner = self

        class ContainedSession(Session):
            pass

        session = ContainedSession(
            bind=self.connection, join_transaction_mode="create_savepoint", expire_on_commit=False,
        )
        self.sessions.append(session)

        def began(db, transaction, connection):
            if connection is not owner.connection or not owner.transaction.is_active:
                owner.reject()
            if owner.active_session not in (None, db):
                owner.reject()
            owner.active_session = db

        def ended(db, transaction):
            if transaction.parent is None and owner.active_session is db:
                owner.active_session = None

        event.listen(session, "after_begin", began)
        event.listen(session, "after_transaction_end", ended)
        event.listen(session, "before_commit", validate_deferred_constraints)
        return session

    def guard_client(self, client, monkeypatch):
        original = client.send

        def request(*args, **kwargs):
            if kwargs.get("stream"):
                self.reject()
            if not self.request_lock.acquire(blocking=False):
                self.reject()
            try:
                return original(*args, **kwargs)
            finally:
                self.request_lock.release()

        monkeypatch.setattr(client, "send", request)

    @contextmanager
    def guards(self, monkeypatch):
        # Patch before callers can ask the lazy application config to read .env.
        from backend.app.core import database
        from backend.app.core import human_auth
        import dotenv
        originals = (database.get_engine, database.get_database_url, database.get_session_factory,
                     database.load_dotenv)
        with monkeypatch.context() as patch:
            for module_name, module in list(sys.modules.items()):
                if module_name.startswith("backend.") and module is not None:
                    for name, value in list(vars(module).items()):
                        if any(value is original for original in originals):
                            patch.setattr(module, name, self.reject)
            # Real JWT signing/verification with a per-scope ephemeral test key;
            # auth_settings() normally loads .env even when DB access is overridden.
            settings = human_auth.AuthSettings(
                secrets.token_urlsafe(48), "a02-existing-rollback-test", 600, 1, False, "lax",
            )
            patch.setattr(human_auth, "auth_settings", lambda: settings)
            patch.setattr(dotenv, "load_dotenv", self.reject)
            # Block both new and cached engines before DBAPI connection checkout.
            patch.setattr(Engine, "connect", self.reject)
            patch.setattr(Engine, "raw_connection", self.reject)

            def commit(connection):
                self.reject()

            def rollback(connection):
                if not self.finishing:
                    self.reject()

            def sql(connection, cursor, statement, parameters, context, executemany):
                normalized = " ".join(statement.upper().split())
                allowed = ("SELECT ", "INSERT ", "UPDATE ", "SAVEPOINT ",
                           "RELEASE SAVEPOINT ", "ROLLBACK TO SAVEPOINT ",
                           "SET CONSTRAINTS ", "SET LOCAL LOCK_TIMEOUT ")
                read_cte = normalized.startswith("WITH ") and not re.search(r"\b(INSERT|UPDATE|DELETE|MERGE)\b", normalized)
                if connection is not self.connection or (not normalized.startswith(allowed) and not read_cte):
                    self.reject()
                if ";" in normalized or any(token in normalized for token in ("NEXTVAL(", "SETVAL(", "DBLINK", "PG_NOTIFY(")):
                    self.reject()

            listeners = (("commit", commit), ("rollback", rollback), ("before_cursor_execute", sql))
            for name, callback in listeners:
                event.listen(self.connection, name, callback)
            try:
                yield
            finally:
                for name, callback in listeners:
                    event.remove(self.connection, name, callback)

    def rollback(self):
        errors = []
        for session in reversed(self.sessions):
            try:
                session.close()
            except Exception:
                errors.append("session close")
        self.finishing = True
        active = self.transaction.is_active
        try:
            if active:
                self.transaction.rollback()
        except Exception:
            errors.append("outer rollback")
        if not active or errors:
            # A rejected Connection.commit()/rollback() can deactivate SQLAlchemy's
            # Transaction even though no DBAPI COMMIT reached the server. Ensure
            # that connection is rolled back too, and still fail containment.
            try:
                self.connection.connection.rollback()
            except Exception:
                errors.append("driver rollback")
        if not active or self.connection.in_transaction() or errors or self.violation:
            fail("Rollback containment failed; do not continue database testing")


@contextmanager
def existing_schema_scope(engine, monkeypatch, report):
    if getattr(engine, "_a02_rollback_failed", False):
        fail("An earlier rollback-mode test failed; further database tests are blocked")
    try:
        with _existing_schema_scope(engine, monkeypatch, report) as scope:
            yield scope
    except BaseException:
        # Even a swallowed connection violation is fatal at teardown. Do not let
        # pytest continue using this engine after any failed rollback-mode case.
        engine._a02_rollback_failed = True
        raise


@contextmanager
def _existing_schema_scope(engine, monkeypatch, report):
    """One connection per test, preflight before writes, no fallback cleanup."""
    target = load_disposable_postgres_target("a02_api")
    if target.schema_mode != "existing-rollback":
        fail("Existing-schema scope requires explicit existing-rollback mode")
    key = secrets.token_bytes(32)
    with engine.connect().execution_options(isolation_level="READ COMMITTED") as connection:
        try:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                verify_disposable_connection(connection, target)
                connection.execute(text("SET LOCAL search_path = pg_catalog, public"))
                validate_schema(connection)
                validate_contents(connection)
                readonly_before = fingerprint(connection, key)
        except Exception:
            fail("Existing-schema read-only preflight failed; no test writes were started")

        transaction = connection.begin()
        scope = RollbackScope(connection, transaction)
        before = None
        try:
            connection.execute(text("SET LOCAL search_path = pg_catalog, public"))
            connection.execute(text("SET LOCAL lock_timeout = '1000ms'"))
            tables = list(connection.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            )).scalars())
            quote = connection.dialect.identifier_preparer.quote
            # Prevent competing DML during baseline capture and the test. NOWAIT
            # rejects concurrent users; these locks cause no schema changes.
            connection.execute(text("LOCK TABLE " + ",".join("public." + quote(t) for t in tables)
                                    + " IN SHARE ROW EXCLUSIVE MODE NOWAIT"))
            validate_schema(connection)
            validate_contents(connection)
            if fingerprint(connection, key) != readonly_before:
                fail("Database state changed while acquiring rollback locks")
            before = readonly_before
            with scope.guards(monkeypatch):
                try:
                    yield scope
                finally:
                    scope.rollback()
        finally:
            if transaction.is_active:
                scope.finishing = True
                transaction.rollback()
            if before is not None:
                with connection.begin():
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    verify_disposable_connection(connection, target)
                    connection.execute(text("SET LOCAL search_path = pg_catalog, public"))
                    after = fingerprint(connection, key)
                equal = before == after
                report("existing_schema_state_equal", str(equal).lower())
                if not equal:
                    fail("Before/after database state differs; no cleanup was attempted")
