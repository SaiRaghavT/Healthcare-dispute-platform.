"""Database-free tests: SQLAlchemy runs against a recording fake DBAPI only.

No network, SQLite, PostgreSQL, schema creation, or test seed data is used.
Live deferred-trigger behavior remains pending separately authorized execution.
"""
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, URL, default
from sqlalchemy.pool import StaticPool

from tests.support import a02_existing_schema as existing
from tests.support.postgres_isolation import UnsafeTestDatabaseConfiguration


class RecordingDriverError(Exception):
    pass


class RecordingDBAPI:
    def __init__(self):
        self.calls = []
        self.fail_immediate = False
        self.fail_rollback = False

    def cursor(self):
        owner = self

        class Cursor:
            description = None
            rowcount = 1

            def execute(self, statement, parameters=None):
                owner.calls.append(statement)
                self.rows = []
                if statement.startswith("SELECT role_id FROM public.app_role"):
                    self.description = [("role_id", None, None, None, None, None, None)]
                    self.rows = [(uuid4(),)]
                if owner.fail_immediate and statement == "SET CONSTRAINTS ALL IMMEDIATE":
                    raise RecordingDriverError("simulated deferred line-count violation")

            def fetchone(self):
                return self.rows.pop(0) if self.rows else None

            def close(self):
                pass

        return Cursor()

    def rollback(self):
        self.calls.append("DBAPI ROLLBACK")
        if self.fail_rollback:
            raise RecordingDriverError("simulated rollback failure")

    def commit(self):
        self.calls.append("DBAPI COMMIT")

    def close(self):
        pass


@pytest.fixture
def recording_scope():
    driver = RecordingDBAPI()
    dialect = default.DefaultDialect(paramstyle="named")
    dialect.dbapi = SimpleNamespace(Error=RecordingDriverError)
    engine = Engine(StaticPool(lambda: driver), dialect, URL.create("recording"))
    connection = engine.connect()
    transaction = connection.begin()
    scope = existing.RollbackScope(connection, transaction)
    driver.calls.clear()
    try:
        yield scope, driver, engine
    finally:
        scope.finishing = True
        if transaction.is_active:
            transaction.rollback()
        connection.close()
        engine.dispose()


def test_reviewed_head_and_explicit_node_allowlist():
    assert existing.repository_heads() == {"20261118_0017"}
    existing.validate_selection(sorted(existing.TARGETS))
    for nodes, options in (
        ([], {}), (["other.py::test_other"], {}),
        (list(existing.TARGETS), {"worker": True}),
        (list(existing.TARGETS), {"workers": "auto"}),
        (list(existing.TARGETS), {"dist": "load"}),
    ):
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            existing.validate_selection(nodes, **options)


def test_application_and_failure_audit_commits_are_savepoints(recording_scope):
    scope, driver, _ = recording_scope
    with scope.session() as request:
        request.execute(text("INSERT INTO reviewed_table VALUES (1)"))
        request.commit()
        request.execute(text("INSERT INTO reviewed_table VALUES (2)"))
        request.rollback()
        # Independent session in application code; same transaction in this mode.
        with scope.session() as audit:
            audit.execute(text("INSERT INTO audit_table VALUES (1)"))
            audit.commit()
    assert scope.transaction.is_active
    assert "DBAPI COMMIT" not in driver.calls
    assert any(s.startswith("ROLLBACK TO SAVEPOINT") for s in driver.calls)
    assert sum(s.startswith("RELEASE SAVEPOINT") for s in driver.calls) == 2
    assert driver.calls.count("SET CONSTRAINTS ALL IMMEDIATE") == 2
    assert driver.calls.count(f"SET CONSTRAINTS {existing.LINE_CONSTRAINT} DEFERRED") == 2
    scope.rollback()
    assert driver.calls[-1] == "DBAPI ROLLBACK"


def test_deferred_constraint_failure_prevents_savepoint_commit(recording_scope):
    scope, driver, _ = recording_scope
    with scope.session() as session:
        session.execute(text("INSERT INTO claim_analysis VALUES (1)"))
        driver.fail_immediate = True
        with pytest.raises(Exception, match="simulated deferred line-count violation"):
            session.commit()
        session.rollback()
    assert not any(s.startswith("RELEASE SAVEPOINT") for s in driver.calls)
    assert not any(s.endswith(" DEFERRED") for s in driver.calls)
    assert scope.transaction.is_active
    scope.rollback()


def test_engine_and_application_fallback_blocked_before_checkout(recording_scope, monkeypatch):
    scope, driver, engine = recording_scope
    from backend.app.core import database
    original = database.get_database_url
    with scope.guards(monkeypatch):
        for action in (engine.connect, engine.raw_connection, database.get_engine,
                       database.get_database_url, database.get_session_factory):
            with pytest.raises(UnsafeTestDatabaseConfiguration, match="escaped"):
                action()
    assert database.get_database_url is original
    assert not driver.calls
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="containment failed"):
        scope.rollback()


@pytest.mark.parametrize("statement", ["CREATE TABLE forbidden (id int)", "DELETE FROM forbidden",
                                      "SELECT 1; COMMIT", "SELECT nextval('s')"])
def test_prohibited_sql_rejected_before_driver(recording_scope, monkeypatch, statement):
    scope, driver, _ = recording_scope
    with scope.guards(monkeypatch):
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            scope.connection.execute(text(statement))
    assert not driver.calls


def test_outer_commit_and_rollback_are_rejected(recording_scope, monkeypatch):
    scope, driver, _ = recording_scope
    with scope.guards(monkeypatch):
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            scope.connection.commit()
    assert "DBAPI COMMIT" not in driver.calls


def test_overlapping_sessions_rejected(recording_scope):
    scope, driver, _ = recording_scope
    with scope.session() as first, scope.session() as second:
        first.execute(text("SELECT 1"))
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            second.execute(text("SELECT 2"))
    assert scope.violation


def test_concurrent_requests_rejected(recording_scope, monkeypatch):
    scope, _, _ = recording_scope
    client = SimpleNamespace(send=lambda: "ok")
    scope.guard_client(client, monkeypatch)
    assert client.send() == "ok"
    scope.request_lock.acquire()
    try:
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            client.send()
    finally:
        scope.request_lock.release()


def test_inactive_outer_transaction_fails_closed(recording_scope):
    scope, driver, _ = recording_scope
    scope.transaction.rollback()
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="containment failed"):
        scope.rollback()


def test_schema_validation_rejects_revision_and_catalog_drift(monkeypatch):
    monkeypatch.setattr(existing, "repository_heads", lambda: {existing.REVISION})
    result = SimpleNamespace(scalars=lambda: iter([existing.REVISION]))
    connection = SimpleNamespace(execute=lambda _: result)
    monkeypatch.setattr(existing, "schema_manifest", lambda _: [])
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="catalog baseline"):
        existing.validate_schema(connection)
    result.scalars = lambda: iter(["wrong-revision"])
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="revision mismatch"):
        existing.validate_schema(connection)


def test_content_pollution_fails_closed():
    connection = SimpleNamespace(execute=lambda _: SimpleNamespace(scalar_one=lambda: 99))
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="contents"):
        existing.validate_contents(connection)


def test_bootstrap_fixture_default_unchanged_and_rollback_skips_all_setup(monkeypatch):
    from tests.unit.provider_preidr import test_a02_api as api
    calls = []
    connection = SimpleNamespace(commit=lambda: calls.append("commit"))

    @contextmanager
    def connect():
        yield connection

    engine = SimpleNamespace(begin=connect, connect=connect, dispose=lambda: calls.append("dispose"))
    monkeypatch.setattr(api, "create_verified_test_engine", lambda _: engine)
    monkeypatch.setattr(api, "_bootstrap_isolated_a01_tables", lambda _: calls.append("base"))
    monkeypatch.setattr(api, "bootstrap_legacy_app_user", lambda _: calls.append("legacy"))
    monkeypatch.setattr(api.alembic_command, "upgrade", lambda cfg, revision: calls.append(revision))
    request = SimpleNamespace(session=SimpleNamespace(items=[SimpleNamespace(nodeid=n) for n in existing.TARGETS]),
                              config=SimpleNamespace(getoption=lambda name, default: default))
    monkeypatch.delenv("PROVIDER_PREIDR_TEST_SCHEMA_MODE", raising=False)
    fixture = api.isolated_api_engine.__wrapped__(request)
    assert next(fixture) is engine
    assert calls == ["base", "legacy", "head", "commit"]
    fixture.close()
    assert calls[-1] == "dispose"
    calls.clear()
    monkeypatch.setenv("PROVIDER_PREIDR_TEST_SCHEMA_MODE", "existing-rollback")
    fixture = api.isolated_api_engine.__wrapped__(request)
    assert next(fixture) is engine
    assert calls == []
    fixture.close()
    assert calls == ["dispose"]


def test_actual_failure_audit_handler_uses_contained_factory(recording_scope, monkeypatch):
    from backend.app.modules.provider_preidr.api import a02_claim_analysis as api
    scope, driver, _ = recording_scope
    monkeypatch.setattr(api, "get_session_factory", lambda: scope.session)
    monkeypatch.setattr(api, "record_business_audit_event",
                        lambda db, **kwargs: db.execute(text("INSERT INTO audit_table VALUES (1)")))
    context = SimpleNamespace(audit_committed=False, user_id=uuid4(), organization_id=uuid4(),
                              resource_type="STAGED_CLAIM", resource_id=uuid4(), request_id=None, request=None)
    with scope.session() as request:
        request.execute(text("SELECT 1"))
        request.rollback()
        api._record_failed_execution(context, source_type="STAGED", error=ValueError("rejected"))
    assert "DBAPI COMMIT" not in driver.calls
    assert sum(s.startswith("RELEASE SAVEPOINT") for s in driver.calls) == 1
    scope.rollback()


def test_authentication_never_loads_dotenv_in_rollback_scope(recording_scope, monkeypatch):
    from backend.app.core import human_auth
    scope, _, _ = recording_scope
    with scope.guards(monkeypatch):
        uid, family = uuid4(), uuid4()
        token, _ = human_auth.create_access_token(uid, family)
        claims = human_auth.decode_access_token(token)
        assert claims["sub"] == str(uid)
        assert claims["sid"] == str(family)
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            human_auth.load_dotenv()


def test_deferred_trigger_catalog_validation(monkeypatch):
    monkeypatch.setattr(existing, "repository_heads", lambda: {existing.REVISION})
    class Connection:
        trigger = (True, True, "O", "fn_enforce_completed_analysis_line_count")

        def execute(self, query):
            return SimpleNamespace(scalars=lambda: iter([existing.REVISION]),
                                   one_or_none=lambda: self.trigger)

    connection = Connection()
    monkeypatch.setattr(existing, "schema_manifest", lambda _: [])
    monkeypatch.setattr(existing, "SCHEMA_SHA256", existing.schema_digest([]))
    existing.validate_schema(connection)
    for row in (None, (True, False, "O", "fn_enforce_completed_analysis_line_count"),
                (True, True, "D", "fn_enforce_completed_analysis_line_count")):
        connection.trigger = row
        with pytest.raises(UnsafeTestDatabaseConfiguration, match="line-count trigger"):
            existing.validate_schema(connection)


def test_fingerprint_detects_changed_rows_and_duplicates_without_returning_values(monkeypatch):
    monkeypatch.setattr(existing, "schema_manifest", lambda _: [])

    class Connection:
        rows = ['{"private":"original"}']
        dialect = SimpleNamespace(identifier_preparer=SimpleNamespace(quote=lambda name: name))

        def execute(self, query):
            if "pg_tables" in str(query):
                return SimpleNamespace(scalars=lambda: iter(f"t{i}" for i in range(34)))
            return iter((row,) for row in self.rows)

    connection = Connection()
    first = existing.fingerprint(connection, b"private ephemeral key")
    assert "original" not in repr(first)
    assert first == existing.fingerprint(connection, b"private ephemeral key")
    assert first != existing.fingerprint(connection, b"different key")
    connection.rows *= 2
    assert first != existing.fingerprint(connection, b"private ephemeral key")
    connection.rows = ['{"private":"changed"}']
    assert first != existing.fingerprint(connection, b"private ephemeral key")


@pytest.fixture
def lifecycle(monkeypatch):
    """A second fake checks orchestration, independent of SQLAlchemy mechanics."""
    calls = []

    class Transaction:
        is_active = True

        def __enter__(self):
            calls.append("begin")
            return self

        def __exit__(self, *args):
            self.is_active = False

        def rollback(self):
            self.is_active = False
            calls.append("rollback")

    class Connection:
        dialect = SimpleNamespace(identifier_preparer=SimpleNamespace(quote=lambda name: name))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append("connection closed")

        def execution_options(self, **kwargs):
            assert kwargs == {"isolation_level": "READ COMMITTED"}
            return self

        def begin(self):
            return Transaction()

        def execute(self, statement):
            calls.append(str(statement))
            return SimpleNamespace(scalars=lambda: iter(["reviewed_table"]))

    class Scope:
        def __init__(self, connection, transaction):
            self.transaction = transaction

        @contextmanager
        def guards(self, patch):
            calls.append("guards installed")
            try:
                yield
            finally:
                calls.append("guards removed")

        def rollback(self):
            self.transaction.rollback()

    def connect():
        calls.append("connect")
        return Connection()

    engine = SimpleNamespace(connect=connect)
    monkeypatch.setattr(existing, "RollbackScope", Scope)
    monkeypatch.setattr(existing, "load_disposable_postgres_target",
                        lambda _: SimpleNamespace(schema_mode="existing-rollback"))
    for name in ("verify_disposable_connection", "validate_schema", "validate_contents"):
        monkeypatch.setattr(existing, name, lambda *args: None)
    monkeypatch.setattr(existing, "fingerprint", lambda *args: calls.append("fingerprint") or "same")
    reports = []
    return engine, calls, reports


def test_state_checked_after_assertion_failure_and_blocks_next_case(lifecycle, monkeypatch):
    engine, calls, reports = lifecycle
    with pytest.raises(AssertionError, match="test assertion"):
        with existing.existing_schema_scope(engine, monkeypatch, lambda *args: reports.append(args)):
            raise AssertionError("test assertion")
    assert calls.count("connect") == 1
    assert calls.count("fingerprint") == 3
    assert calls.count("SET TRANSACTION READ ONLY") == 2
    locked = next(i for i, call in enumerate(calls) if call.startswith("LOCK TABLE"))
    assert calls.index("fingerprint") < locked < calls.index("guards installed")
    assert calls.index("rollback") < len(calls) - 1 - calls[::-1].index("fingerprint")
    assert reports == [("existing_schema_state_equal", "true")]
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="earlier"):
        with existing.existing_schema_scope(engine, monkeypatch, lambda *args: None):
            pytest.fail("must never execute")
    assert calls.count("connect") == 1


def test_state_mismatch_fails_closed_without_cleanup(lifecycle, monkeypatch):
    engine, calls, reports = lifecycle
    snapshots = iter(["before", "before", "different"])
    monkeypatch.setattr(existing, "fingerprint", lambda *args: next(snapshots))
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="state differs"):
        with existing.existing_schema_scope(engine, monkeypatch, lambda *args: reports.append(args)):
            pass
    assert reports == [("existing_schema_state_equal", "false")]
    assert not any(word in statement.upper() for statement in calls for word in ("DELETE", "TRUNCATE", "DROP"))


def test_preflight_failure_precedes_test_transaction(lifecycle, monkeypatch):
    engine, calls, _ = lifecycle
    monkeypatch.setattr(existing, "validate_schema", lambda _: existing.fail("bad schema"))
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="no test writes"):
        with existing.existing_schema_scope(engine, monkeypatch, lambda *args: None):
            pytest.fail("must never execute")
    assert "SET TRANSACTION READ ONLY" in calls
    assert "guards installed" not in calls
    assert "fingerprint" not in calls


def test_identity_is_checked_before_changing_catalog_search_path(lifecycle, monkeypatch):
    engine, calls, reports = lifecycle
    checks = []

    def verify(connection, target):
        # The connection must still use its default public schema, rather than
        # the temporary catalog-first search path used to normalize fingerprints.
        assert calls[-1] == "SET TRANSACTION READ ONLY"
        checks.append(True)

    monkeypatch.setattr(existing, "verify_disposable_connection", verify)
    with existing.existing_schema_scope(engine, monkeypatch, lambda *args: reports.append(args)):
        pass
    assert len(checks) == 2
    assert reports == [("existing_schema_state_equal", "true")]


def test_session_close_and_rollback_failures_are_fatal(recording_scope, monkeypatch):
    scope, driver, _ = recording_scope
    session = scope.session()
    monkeypatch.setattr(session, "close", lambda: (_ for _ in ()).throw(RuntimeError("close failed")))
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="containment failed"):
        scope.rollback()
    assert not scope.transaction.is_active


def test_outer_rollback_error_attempts_driver_rollback_and_fails(recording_scope, monkeypatch):
    scope, driver, _ = recording_scope
    with monkeypatch.context() as patch:
        patch.setattr(scope, "transaction", SimpleNamespace(
            is_active=True,
            rollback=lambda: (_ for _ in ()).throw(RuntimeError("rollback failed")),
        ))
        with pytest.raises(UnsafeTestDatabaseConfiguration, match="containment failed"):
            scope.rollback()
    assert driver.calls == ["DBAPI ROLLBACK"]


def test_direct_connection_rollback_is_rejected(recording_scope, monkeypatch):
    scope, driver, _ = recording_scope
    with scope.guards(monkeypatch):
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            scope.connection.rollback()
    assert "DBAPI ROLLBACK" not in driver.calls
    with pytest.raises(UnsafeTestDatabaseConfiguration):
        scope.rollback()
    assert "DBAPI ROLLBACK" in driver.calls


def test_auth_fixture_teardown_restores_guards_before_outer_rollback(recording_scope, monkeypatch):
    from tests.unit.provider_preidr import test_a02_api as api
    from backend.app.modules.provider_preidr.api import a02_claim_analysis as a02_api
    scope, driver, engine = recording_scope
    original = a02_api.get_session_factory
    monkeypatch.setenv("PROVIDER_PREIDR_TEST_SCHEMA_MODE", "existing-rollback")
    with scope.guards(monkeypatch):
        guard = a02_api.get_session_factory
        fixture = api.api_client.__wrapped__(engine, monkeypatch, scope.session)
        client = next(fixture)
        assert client.headers["Authorization"].startswith("Bearer ")
        assert a02_api.get_session_factory() == scope.session
        fixture.close()
        assert a02_api.get_session_factory == guard
        assert not api.app.dependency_overrides
        assert api._API_TEST_USER_ID is None
        scope.rollback()
    assert a02_api.get_session_factory is original
    assert "DBAPI COMMIT" not in driver.calls


def test_reviewed_tests_have_no_direct_engine_bound_sessions():
    import ast
    from pathlib import Path
    tree = ast.parse(Path(existing.TEST_FILE).read_text(encoding="utf-8"))
    names = {node.rsplit("::", 1)[1] for node in existing.TARGETS}
    for function in tree.body:
        if isinstance(function, ast.FunctionDef) and function.name in names:
            assert "a02_session_factory" in {arg.arg for arg in function.args.args}
            assert not any(isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                           and call.func.id == "Session" for call in ast.walk(function))
