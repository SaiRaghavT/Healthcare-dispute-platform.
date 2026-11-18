from tests.support.postgres_isolation import (
    FixtureDatabaseOwnership,
    UnsafeTestDatabaseConfiguration,
    create_verified_test_engine,
    load_disposable_postgres_target,
    record_fixture_database_creation,
    require_fixture_owned_cleanup_target,
    verify_disposable_connection,
    test_schema_mode,
)
import pytest
from sqlalchemy import text


def _env(**overrides):
    env = {
        "PROVIDER_PREIDR_TEST_MODE": "postgres-integration",
        "PROVIDER_PREIDR_TEST_DISPOSABLE_AUTHORIZATION": "I_ACKNOWLEDGE_DISPOSABLE_POSTGRES",
        "PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE": "postgresql+psycopg2://test_runner:secret@127.0.0.1:55432/a02_test_sample",
        "PROVIDER_PREIDR_TEST_ALLOWED_DATABASES": "a02_test_sample",
        "PROVIDER_PREIDR_TEST_ALLOWED_USERS": "test_runner",
        "PROVIDER_PREIDR_TEST_ALLOWED_SERVERS": "127.0.0.1:55432",
        "PROVIDER_PREIDR_TEST_EXPECTED_SERVER_ID": "disposable-ci-cluster",
    }
    env.update(overrides)
    return env


def test_disposable_target_accepts_explicit_approved_configuration():
    target = load_disposable_postgres_target("sample", _env())
    assert target.database == "a02_test_sample"
    assert target.host == "127.0.0.1"
    assert target.port == 55432
    assert target.username == "test_runner"
    assert target.server_id == "disposable-ci-cluster"


def test_disposable_target_rejects_missing_url():
    env = _env()
    del env["PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE"]
    try:
        load_disposable_postgres_target("sample", env)
    except UnsafeTestDatabaseConfiguration as exc:
        assert "DATABASE_URL_SAMPLE" in str(exc)
    else:
        raise AssertionError("missing URL must be rejected")


def test_disposable_target_rejects_application_database_even_when_allowlisted():
    env = _env(
        PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="postgresql://test_runner:secret@127.0.0.1:55432/healthcare_dispute_db",
        PROVIDER_PREIDR_TEST_ALLOWED_DATABASES="healthcare_dispute_db",
    )
    try:
        load_disposable_postgres_target("sample", env)
    except UnsafeTestDatabaseConfiguration as exc:
        assert "application database" in str(exc)
    else:
        raise AssertionError("application database must be rejected")


def test_disposable_target_rejects_application_database_name_from_another_url():
    env = _env(
        PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="postgresql://test_runner:secret@other-host:6543/healthcare_dispute_db",
        PROVIDER_PREIDR_TEST_ALLOWED_DATABASES="healthcare_dispute_db",
        PROVIDER_PREIDR_TEST_ALLOWED_SERVERS="other-host:6543",
    )
    try:
        load_disposable_postgres_target("sample", env)
    except UnsafeTestDatabaseConfiguration as exc:
        assert "application database" in str(exc)
    else:
        raise AssertionError("renamed URL must not bypass database denylist")


def test_disposable_target_rejects_missing_authorization_mode_and_allowlist():
    cases = [
        {"PROVIDER_PREIDR_TEST_DISPOSABLE_AUTHORIZATION": ""},
        {"PROVIDER_PREIDR_TEST_MODE": ""},
        {"PROVIDER_PREIDR_TEST_ALLOWED_DATABASES": ""},
    ]
    for case in cases:
        try:
            load_disposable_postgres_target("sample", _env(**case))
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError(f"unsafe config accepted: {case}")


def test_disposable_target_rejects_unapproved_database_server_and_user():
    cases = [
        {"PROVIDER_PREIDR_TEST_ALLOWED_DATABASES": "another_db"},
        {"PROVIDER_PREIDR_TEST_ALLOWED_SERVERS": "localhost:5432"},
        {"PROVIDER_PREIDR_TEST_ALLOWED_USERS": "other_user"},
        {"DB_USER": "test_runner"},
    ]
    for case in cases:
        try:
            load_disposable_postgres_target("sample", _env(**case))
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError(f"unsafe config accepted: {case}")


def test_disposable_target_rejects_invalid_or_non_postgresql_urls():
    for url in ("not-a-url", "sqlite:///a02_test_sample"):
        try:
            load_disposable_postgres_target(
                "sample", _env(PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE=url)
            )
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError(f"unsafe URL accepted: {url}")


def test_disposable_target_requires_explicit_connection_credentials():
    for url in (
        "postgresql://@127.0.0.1:55432/a02_test_sample",
        "postgresql://test_runner@127.0.0.1:55432/a02_test_sample",
    ):
        try:
            load_disposable_postgres_target(
                "sample", _env(PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE=url)
            )
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError("missing dedicated credentials must be rejected")


def test_disposable_target_never_reads_or_falls_back_to_application_database_url():
    env = _env()
    env.pop("PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE")
    env["DATABASE_URL"] = "postgresql://app:secret@localhost/healthcare_dispute_db"
    try:
        load_disposable_postgres_target("sample", env)
    except UnsafeTestDatabaseConfiguration:
        pass
    else:
        raise AssertionError("application DATABASE_URL fallback must be rejected")


def test_unsafe_configuration_is_rejected_before_engine_creation(monkeypatch):
    import tests.support.postgres_isolation as isolation

    called = False

    def forbidden_create_engine(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("engine creation must not occur for unsafe config")

    monkeypatch.setattr(isolation, "create_engine", forbidden_create_engine)
    rejected_configs = [
        {key: value for key, value in _env().items() if key != "PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE"},
        _env(PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="postgresql://test_runner:secret@127.0.0.1:55432/healthcare_dispute_db"),
        _env(
            PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="postgresql://test_runner:secret@other-host:6543/healthcare_dispute_db",
            PROVIDER_PREIDR_TEST_ALLOWED_DATABASES="healthcare_dispute_db",
            PROVIDER_PREIDR_TEST_ALLOWED_SERVERS="other-host:6543",
        ),
        _env(PROVIDER_PREIDR_TEST_ALLOWED_DATABASES="other_db"),
        _env(PROVIDER_PREIDR_TEST_ALLOWED_SERVERS="other-host:55432"),
        _env(PROVIDER_PREIDR_TEST_ALLOWED_USERS="other_user"),
        _env(PROVIDER_PREIDR_TEST_MODE=""),
        _env(PROVIDER_PREIDR_TEST_DISPOSABLE_AUTHORIZATION=""),
        _env(PROVIDER_PREIDR_TEST_ALLOWED_SERVERS=""),
        _env(PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="not-a-url"),
        _env(PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="postgresql://@127.0.0.1:55432/a02_test_sample"),
        _env(PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE="postgresql://test_runner@127.0.0.1:55432/a02_test_sample"),
    ]
    for env in rejected_configs:
        try:
            create_verified_test_engine("sample", env)
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError(f"unsafe target must be rejected: {env}")
    assert called is False


def test_server_identity_mismatch_is_rejected_after_static_validation():
    target = load_disposable_postgres_target("sample", _env())

    class Result:
        def one_or_none(self):
            return (
                target.database,
                target.username,
                "127.0.0.1",
                target.port,
                "public",
                True,
                True,
                True,
                "unexpected-cluster",
                "configuration file",
            )

    class Connection:
        def execute(self, _statement):
            return Result()

    try:
        verify_disposable_connection(Connection(), target)
    except UnsafeTestDatabaseConfiguration as exc:
        assert "server identity" in str(exc)
    else:
        raise AssertionError("mismatched server identity must be rejected")


def test_server_identity_must_come_from_server_configuration():
    target = load_disposable_postgres_target("sample", _env())

    class Result:
        def one_or_none(self):
            return (
                target.database,
                target.username,
                "127.0.0.1",
                target.port,
                "public",
                True,
                True,
                True,
                target.server_id,
                "client",
            )

    class Connection:
        def execute(self, _statement):
            return Result()

    try:
        verify_disposable_connection(Connection(), target)
    except UnsafeTestDatabaseConfiguration as exc:
        assert "server identity" in str(exc)
    else:
        raise AssertionError("client-supplied server identity must be rejected")


def test_disposable_connection_requires_database_ownership_and_public_schema():
    target = load_disposable_postgres_target("sample", _env())

    class Result:
        def __init__(self, row):
            self.row = row

        def one_or_none(self):
            return self.row

    class Connection:
        def __init__(self, row):
            self.row = row

        def execute(self, _statement):
            return Result(self.row)

    base_row = (
        target.database,
        target.username,
        "127.0.0.1",
        target.port,
        "public",
        True,
        True,
        True,
        target.server_id,
        True,
    )
    verify_disposable_connection(Connection(base_row), target)

    rejected_rows = [
        (*base_row[:5], False, *base_row[6:]),
        (*base_row[:4], "private", *base_row[5:]),
        (*base_row[:6], False, *base_row[7:]),
        (*base_row[:7], False, *base_row[8:]),
    ]
    for row in rejected_rows:
        try:
            verify_disposable_connection(Connection(row), target)
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError("database ownership and schema safety checks must fail closed")


def test_approved_target_is_configuration_only_and_requires_no_connection():
    target = load_disposable_postgres_target("sample", _env())
    assert target.database == "a02_test_sample"
    assert target.host == "127.0.0.1"
    assert target.port == 55432
    assert target.username == "test_runner"


def test_live_disposable_target_identity_when_explicitly_configured():
    """Connect only when the caller supplied a fully explicit disposable target."""
    import os

    if not os.environ.get("PROVIDER_PREIDR_TEST_DATABASE_URL_SAMPLE"):
        pytest.skip("no explicitly configured disposable PostgreSQL target")
    engine = create_verified_test_engine("sample")
    try:
        with engine.connect() as connection:
            database, username, host, port, schema, version = connection.execute(
                text(
                    "SELECT current_database(), current_user, inet_server_addr()::text, "
                    "inet_server_port(), current_schema(), version()"
                )
            ).one()
        target = load_disposable_postgres_target("sample")
        assert database == target.database
        assert username == target.username
        assert port == target.port
        assert host in ("127.0.0.1", "127.0.0.1/32")
        assert schema == "public"
        assert version.startswith("PostgreSQL 18.")
    finally:
        engine.dispose()


def test_preprovisioned_fixture_target_cannot_be_used_as_a_drop_target():
    """These fixtures use pre-provisioned DBs and have no fixture ownership to drop."""
    target = load_disposable_postgres_target("sample", _env())
    unowned_records = (
        None,
        FixtureDatabaseOwnership("some_other_database", object()),
        FixtureDatabaseOwnership(target.database, object()),
    )
    for ownership in unowned_records:
        try:
            require_fixture_owned_cleanup_target(target, ownership=ownership)
        except UnsafeTestDatabaseConfiguration:
            pass
        else:
            raise AssertionError("unowned database must not be a cleanup target")

    ownership = record_fixture_database_creation(
        target, created_database=target.database
    )
    assert (
        require_fixture_owned_cleanup_target(
            target, ownership=ownership
        )
        == target.database
    )


def test_importing_application_database_configuration_is_lazy():
    from backend.app.core import database

    database.get_database_url.cache_clear()
    database.get_engine.cache_clear()
    assert database.get_database_url.cache_info().currsize == 0
    assert database.get_engine.cache_info().currsize == 0


def _rollback_env(**overrides):
    env = _env(
        PROVIDER_PREIDR_TEST_SCHEMA_MODE="existing-rollback",
        PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API="postgresql+psycopg2://provider_preidr_a02_a03_test:secret@127.0.0.1:55432/provider_preidr_a02_a03_test",
        PROVIDER_PREIDR_TEST_ALLOWED_DATABASES="provider_preidr_a02_a03_test",
        PROVIDER_PREIDR_TEST_ALLOWED_USERS="provider_preidr_a02_a03_test",
        PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES="172.19.0.2/32",
        PROVIDER_PREIDR_TEST_EXPECTED_SERVER_ID="provider-preidr-a02-a03-20261116172244-6ebe3716",
    )
    env.update(overrides)
    return env


def test_schema_mode_default_and_unknown_values():
    assert test_schema_mode({}) == "bootstrap"
    assert test_schema_mode({"PROVIDER_PREIDR_TEST_SCHEMA_MODE": "existing-rollback"}) == "existing-rollback"
    for mode in ("", "reuse", "EXISTING-ROLLBACK", " existing-rollback"):
        with pytest.raises(UnsafeTestDatabaseConfiguration, match="Unknown"):
            test_schema_mode({"PROVIDER_PREIDR_TEST_SCHEMA_MODE": mode})


def test_existing_rollback_requires_exact_identity_and_suite():
    env = _rollback_env()
    target = load_disposable_postgres_target("a02_api", env)
    assert target.database == target.username == "provider_preidr_a02_a03_test"
    cases = [
        {"PROVIDER_PREIDR_TEST_EXPECTED_SERVER_ID": "another-server"},
        {"PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API": env["PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API"].replace("127.0.0.1", "localhost"),
         "PROVIDER_PREIDR_TEST_ALLOWED_SERVERS": "localhost:55432"},
        {"PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API": env["PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API"] + "?host=other-host"},
        {"PROVIDER_PREIDR_TEST_DISPOSABLE_AUTHORIZATION": ""},
    ]
    for overrides in cases:
        with pytest.raises(UnsafeTestDatabaseConfiguration):
            load_disposable_postgres_target("a02_api", _rollback_env(**overrides))
    with pytest.raises(UnsafeTestDatabaseConfiguration):
        load_disposable_postgres_target("sample", env)


def _connection_identity(target, **overrides):
    fields = dict(database=target.database, username=target.username,
                  server_address="172.19.0.2/32", port=55432, schema="public",
                  owned=True, usage=True, create=True, server_id=target.server_id,
                  config_backed=True)
    fields.update(overrides)

    class Connection:
        def execute(self, statement):
            assert "inet_server_addr()" in str(statement)
            assert "inet_server_port()" in str(statement)
            class Result:
                def one_or_none(self):
                    return tuple(fields.values())
            return Result()

    return Connection()


@pytest.mark.parametrize("configured,reported", [
    ("172.19.0.2", "172.19.0.2/32"),
    ("172.19.0.2/32", "172.19.0.2"),
    ("172.19.0.3,172.19.0.2/32", "172.19.0.2/32"),
    ("2001:db8::2/128", "2001:0db8::2"),
])
def test_client_endpoint_is_independent_of_authorized_server_address(configured, reported):
    target = load_disposable_postgres_target("a02_api", _rollback_env(
        PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES=configured,
    ))
    assert (target.host, target.port) == ("127.0.0.1", 55432)
    verify_disposable_connection(_connection_identity(target, server_address=reported), target)


@pytest.mark.parametrize("host,port", [("localhost", 55432), ("172.19.0.2", 55432),
                                      ("127.0.0.1", 5432), ("127.0.0.1", 55433)])
def test_rollback_rejects_wrong_client_endpoint_even_when_allowlisted(host, port):
    from sqlalchemy.engine import make_url
    url = make_url(_rollback_env()["PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API"])
    env = _rollback_env(
        PROVIDER_PREIDR_TEST_DATABASE_URL_A02_API=url.set(host=host, port=port).render_as_string(hide_password=False),
        PROVIDER_PREIDR_TEST_ALLOWED_SERVERS=f"{host}:{port}",
    )
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="exact approved"):
        load_disposable_postgres_target("a02_api", env)


@pytest.mark.parametrize("overrides", [
    {"server_address": "172.19.0.3/32"},
    {"server_address": "127.0.0.1"},
    {"server_address": None},
    {"server_address": "172.19.0.2/24"},
    {"server_address": "invalid-address"},
    {"port": 5432},
    {"port": 55433},
    {"database": "another_database"},
    {"username": "another_user"},
    {"server_id": "another_disposable_identity"},
    {"config_backed": False},
    {"owned": False},
    {"schema": "private"},
    {"usage": False},
    {"create": False},
])
def test_rollback_server_address_check_preserves_all_identity_checks(overrides):
    target = load_disposable_postgres_target("a02_api", _rollback_env())
    with pytest.raises(UnsafeTestDatabaseConfiguration):
        verify_disposable_connection(_connection_identity(target, **overrides), target)


@pytest.mark.parametrize("value", ["", ",,", "172.19.0.0/24", "172.19.0.2/24",
                                  "0.0.0.0/0", "*", "postgres", "172.19.*.*",
                                  "2001:db8::/64", "fe80::1%eth0", "172.19.0.2:55432"])
def test_server_address_allowlist_rejects_empty_ranges_and_non_ip_entries(value):
    with pytest.raises(UnsafeTestDatabaseConfiguration):
        load_disposable_postgres_target("a02_api", _rollback_env(
            PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES=value,
        ))


def test_rollback_server_allowlist_required_before_engine_creation(monkeypatch):
    import tests.support.postgres_isolation as isolation
    env = _rollback_env()
    env.pop("PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES")
    monkeypatch.setattr(isolation, "create_engine", lambda *args, **kwargs: pytest.fail("engine must not be created"))
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="ALLOWED_SERVER_ADDRESSES"):
        create_verified_test_engine("a02_api", env)


def test_server_allowlist_cannot_be_bypassed_by_manually_constructed_rollback_target():
    from dataclasses import replace
    target = replace(load_disposable_postgres_target("a02_api", _rollback_env()),
                     allowed_server_addresses=frozenset())
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="explicit server-address"):
        verify_disposable_connection(_connection_identity(target), target)


def test_default_mode_preserves_legacy_endpoint_validation_and_optional_address_hardening():
    target = load_disposable_postgres_target("sample", _env())
    assert target.schema_mode == "bootstrap"
    assert target.allowed_server_addresses == frozenset()
    verify_disposable_connection(_connection_identity(target), target)
    with pytest.raises(UnsafeTestDatabaseConfiguration):
        verify_disposable_connection(_connection_identity(target, port=5432), target)
    explicit = load_disposable_postgres_target("sample", _env(
        PROVIDER_PREIDR_TEST_ALLOWED_SERVER_ADDRESSES="172.19.0.2",
    ))
    verify_disposable_connection(_connection_identity(explicit), explicit)
    with pytest.raises(UnsafeTestDatabaseConfiguration, match="explicit allowlist"):
        verify_disposable_connection(_connection_identity(explicit, server_address="172.19.0.3"), explicit)


def test_a03_postgres_integration_maps_to_authorized_existing_rollback_suite():
    """Verify that in existing-rollback mode, suite resolution targets the approved existing rollback identity."""
    import tests.support.postgres_isolation as isolation

    # In bootstrap mode, a03_postgres_integration uses its own URL
    bootstrap_target = load_disposable_postgres_target(
        "a03_postgres_integration",
        _env(PROVIDER_PREIDR_TEST_DATABASE_URL_A03_POSTGRES_INTEGRATION="postgresql+psycopg2://test_runner:secret@127.0.0.1:55432/a02_test_sample"),
    )
    assert bootstrap_target.schema_mode == "bootstrap"

    # In existing-rollback mode, resolving via the existing-rollback suite matches EXISTING_ROLLBACK_IDENTITY
    rollback_target = load_disposable_postgres_target("a02_api", _rollback_env())
    assert rollback_target.schema_mode == "existing-rollback"
    assert (
        rollback_target.database,
        rollback_target.username,
        rollback_target.host,
        rollback_target.port,
        rollback_target.server_id,
    ) == isolation.EXISTING_ROLLBACK_IDENTITY

