"""A06-specific safety checks that do not open a PostgreSQL connection."""

from types import SimpleNamespace

import pytest

from tests.support import a06_db_bootstrap as bootstrap
from tests.support.postgres_isolation import (
    UnsafeTestDatabaseConfiguration,
    load_disposable_postgres_target,
    verify_disposable_connection,
)


def a06_config():
    return {
        "PROVIDER_PREIDR_TEST_MODE": "postgres-integration",
        "PROVIDER_PREIDR_TEST_DISPOSABLE_AUTHORIZATION": "I_ACKNOWLEDGE_DISPOSABLE_POSTGRES",
        "PROVIDER_PREIDR_TEST_DATABASE_URL_A06": "postgresql://a06_owner:fixture@127.0.0.1:55433/provider_preidr_a06_test",
        "PROVIDER_PREIDR_TEST_ALLOWED_DATABASES": "provider_preidr_a06_test",
        "PROVIDER_PREIDR_TEST_ALLOWED_USERS": "a06_owner",
        "PROVIDER_PREIDR_TEST_ALLOWED_SERVERS": "127.0.0.1:55433",
        "PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES": "127.0.0.1",
        "PROVIDER_PREIDR_TEST_EXPECTED_SERVER_ID": "a06-test-marker",
    }


@pytest.mark.parametrize(("replace", "replacement", "message"), [
    ("provider_preidr_a06_test", "healthcare_dispute_db", "application database"),
    ("provider_preidr_a06_test", "wrong_db", "disposable allowlist"),
    (":55433", ":5432", "server allowlist"),
    ("a06_owner", "wrong_user", "dedicated-user allowlist"),
])
def test_static_guard_rejects_wrong_a06_url(replace, replacement, message):
    env = a06_config()
    key = "PROVIDER_PREIDR_TEST_DATABASE_URL_A06"
    env[key] = env[key].replace(replace, replacement)
    if replacement == "healthcare_dispute_db":
        env["PROVIDER_PREIDR_TEST_ALLOWED_DATABASES"] = replacement
    with pytest.raises(UnsafeTestDatabaseConfiguration, match=message):
        load_disposable_postgres_target("a06", env)


def test_a06_has_no_application_database_fallback():
    env = a06_config()
    del env["PROVIDER_PREIDR_TEST_DATABASE_URL_A06"]
    env["DATABASE_URL"] = "postgresql://application:fixture@localhost:5432/healthcare_dispute_db"
    env["DB_NAME"] = "healthcare_dispute_db"
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="DATABASE_URL_A06"):
        load_disposable_postgres_target("a06", env)


@pytest.mark.parametrize(("column", "incorrect"), [
    (0, "another_database"), (1, "another_user"), (3, 5432),
    (8, None), (8, "wrong-marker"), (9, False),
])
def test_live_identity_checks_reject_unsafe_catalog_result(column, incorrect):
    target = load_disposable_postgres_target("a06", a06_config())
    row = [target.database, target.username, "127.0.0.1", target.port, "public",
           True, True, True, target.server_id, True]
    row[column] = incorrect
    connection = SimpleNamespace(execute=lambda statement: SimpleNamespace(one_or_none=lambda: tuple(row)))
    with pytest.raises(UnsafeTestDatabaseConfiguration):
        verify_disposable_connection(connection, target)


def test_alembic_receives_only_guarded_connection(monkeypatch):
    connection = object()
    target = object()
    calls = []

    def load(suite):
        assert suite == "a06"
        return target

    def verify(conn, configured_target):
        assert conn is connection and configured_target is target
        calls.append("verified")

    def upgrade(config, revision):
        assert calls == ["verified"]
        assert config.attributes["connection"] is connection
        assert revision == bootstrap.BASELINE
        calls.append("upgrade requested")

    monkeypatch.setattr(bootstrap, "load_disposable_postgres_target", load)
    monkeypatch.setattr(bootstrap, "verify_disposable_connection", verify)
    monkeypatch.setattr(bootstrap.command, "upgrade", upgrade)
    monkeypatch.setattr(bootstrap, "assert_catalog", lambda conn, revision: calls.append("catalog checked"))
    bootstrap.migrate_verified_a06(connection, bootstrap.BASELINE)
    assert calls == ["verified", "upgrade requested", "catalog checked"]


def test_identity_failure_prevents_alembic(monkeypatch):
    def reject(*args):
        raise UnsafeTestDatabaseConfiguration("missing marker")

    monkeypatch.setattr(bootstrap, "load_disposable_postgres_target", lambda name: object())
    monkeypatch.setattr(bootstrap, "verify_disposable_connection", reject)
    monkeypatch.setattr(bootstrap.command, "upgrade", lambda *args: pytest.fail("Alembic must not run"))
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="missing marker"):
        bootstrap.migrate_verified_a06(object(), bootstrap.BASELINE)
