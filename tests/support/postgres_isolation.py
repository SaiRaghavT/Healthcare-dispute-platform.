"""Fail-closed configuration for explicitly disposable PostgreSQL tests.

This module is intentionally independent of the application database settings:
it never loads the repository .env file or falls back to DATABASE_URL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import ip_interface
import os
from typing import Mapping

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL, make_url


class UnsafeTestDatabaseConfiguration(RuntimeError):
    """Raised before database work when an integration target is not approved."""


_PREFIX = "PROVIDER_PREIDR_TEST_"
_DENIED_DATABASES = {"healthcare_dispute_db"}
_DISPOSABLE_ACK = "I_ACKNOWLEDGE_DISPOSABLE_POSTGRES"
_FIXTURE_OWNERSHIP_TOKEN = object()

EXISTING_ROLLBACK_IDENTITY = (
    "provider_preidr_a02_a03_test", "provider_preidr_a02_a03_test",
    "127.0.0.1", 55432, "provider-preidr-a02-a03-20261116172244-6ebe3716",
)


def test_schema_mode(environ: Mapping[str, str] | None = None) -> str:
    """An absent setting preserves the original bootstrap path; no implicit reuse."""
    env = os.environ if environ is None else environ
    mode = env.get("PROVIDER_PREIDR_TEST_SCHEMA_MODE", "bootstrap")
    if mode not in {"bootstrap", "existing-rollback"}:
        raise UnsafeTestDatabaseConfiguration("Unknown PostgreSQL test schema mode")
    return mode


test_schema_mode.__test__ = False


@dataclass(frozen=True)
class DisposablePostgresTarget:
    url: URL
    database: str
    host: str
    port: int
    username: str
    server_id: str
    schema_mode: str = "bootstrap"
    allowed_server_addresses: frozenset[str] = frozenset()


@dataclass(frozen=True)
class FixtureDatabaseOwnership:
    """Capability returned only after a fixture records its own DB creation."""

    database: str
    _token: object = field(repr=False, compare=False)


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key, "").strip()
    if not value:
        raise UnsafeTestDatabaseConfiguration(f"Missing required test setting: {key}")
    return value


def _exact_server_address(value: str) -> str:
    """Canonicalize an IP host, never a subnet, hostname or discovered default."""
    try:
        if "%" in value:
            raise ValueError("scoped addresses are not authorized host literals")
        address = ip_interface(value)
        if address.network.prefixlen != address.max_prefixlen:
            raise ValueError("network ranges are not exact host entries")
        return str(address.ip)
    except ValueError:
        raise UnsafeTestDatabaseConfiguration(
            "Server addresses must be exact IP literals with optional /32 or /128 host masks"
        ) from None


def load_disposable_postgres_target(
    suite: str,
    environ: Mapping[str, str] | None = None,
) -> DisposablePostgresTarget:
    """Validate a pre-provisioned suite database without opening a connection."""
    env = os.environ if environ is None else environ
    suffix = "_" + "".join(ch if ch.isalnum() else "_" for ch in suite.upper())
    if _required(env, f"{_PREFIX}MODE") != "postgres-integration":
        raise UnsafeTestDatabaseConfiguration("Explicit PostgreSQL integration test mode is required")
    if _required(env, f"{_PREFIX}DISPOSABLE_AUTHORIZATION") != _DISPOSABLE_ACK:
        raise UnsafeTestDatabaseConfiguration("Explicit disposable-database authorization is required")

    raw_url = _required(env, f"{_PREFIX}DATABASE_URL{suffix}")
    try:
        url = make_url(raw_url)
    except Exception as exc:
        raise UnsafeTestDatabaseConfiguration("Test database URL is invalid") from exc

    if not url.drivername.startswith("postgresql"):
        raise UnsafeTestDatabaseConfiguration("Integration target must use PostgreSQL")
    database = (url.database or "").strip()
    if not database:
        raise UnsafeTestDatabaseConfiguration("Test database URL must name a database")
    if database.casefold() in _DENIED_DATABASES:
        raise UnsafeTestDatabaseConfiguration("The application database is forbidden as a test target")

    allowed_databases = {
        item.strip() for item in _required(env, f"{_PREFIX}ALLOWED_DATABASES").split(",") if item.strip()
    }
    if database not in allowed_databases:
        raise UnsafeTestDatabaseConfiguration("Test database is not on the explicit disposable allowlist")

    host = url.host or ""
    port = url.port
    username = url.username or ""
    if not host or port is None or not username or not url.password:
        raise UnsafeTestDatabaseConfiguration("Dedicated PostgreSQL host, port, username, and password are required")

    allowed_users = {item.strip() for item in _required(env, f"{_PREFIX}ALLOWED_USERS").split(",") if item.strip()}
    if username not in allowed_users:
        raise UnsafeTestDatabaseConfiguration("Test credentials are not on the explicit dedicated-user allowlist")
    app_user = env.get("DB_USER", "").strip()
    if app_user and username == app_user:
        raise UnsafeTestDatabaseConfiguration("Integration tests may not reuse the application database user")

    # Backward-compatible name: these are client URL endpoints, not server IPs.
    allowed_servers = {item.strip() for item in _required(env, f"{_PREFIX}ALLOWED_SERVERS").split(",") if item.strip()}
    server_key = f"{host}:{port}"
    if server_key not in allowed_servers:
        raise UnsafeTestDatabaseConfiguration("PostgreSQL host and port are not on the disposable server allowlist")
    server_id = _required(env, f"{_PREFIX}EXPECTED_SERVER_ID")

    mode = test_schema_mode(env)
    address_key = f"{_PREFIX}ALLOWED_SERVER_ADDRESSES"
    allowed_addresses: frozenset[str] = frozenset()
    if mode == "existing-rollback" or address_key in env:
        allowed_addresses = frozenset(
            _exact_server_address(item.strip())
            for item in _required(env, address_key).split(",") if item.strip()
        )
        if not allowed_addresses:
            raise UnsafeTestDatabaseConfiguration("Explicit PostgreSQL server-address allowlist is empty")
    target = DisposablePostgresTarget(
        url, database, host, port, username, server_id, mode, allowed_addresses
    )
    if mode == "existing-rollback":
        if suite != "a02_api" or (
            database, username, host, port, server_id
        ) != EXISTING_ROLLBACK_IDENTITY or url.query:
            raise UnsafeTestDatabaseConfiguration("Existing rollback mode requires the exact approved A02 target")
    return target



def verify_disposable_connection(connection, target: DisposablePostgresTarget) -> None:
    """Verify the connected PostgreSQL identity before any DDL or migration."""

    row = connection.execute(
        text(
            """
            SELECT
                current_database(),
                current_user,
                inet_server_addr()::text,
                inet_server_port(),
                current_schema(),
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_database
                    WHERE datname = current_database()
                      AND pg_catalog.pg_get_userbyid(datdba) = current_user
                ),
                has_schema_privilege(current_user, 'public', 'USAGE'),
                has_schema_privilege(current_user, 'public', 'CREATE'),
                current_setting(
                    'provider_preidr.disposable_id',
                    true
                ),
                EXISTS (
                    SELECT 1
                    FROM pg_catalog.pg_file_settings
                    WHERE name = 'provider_preidr.disposable_id'
                      AND setting = current_setting(
                          'provider_preidr.disposable_id',
                          true
                      )
                      AND applied IS TRUE
                      AND error IS NULL
                      AND sourcefile IS NOT NULL
                )
            """
        )
    ).one_or_none()

    if row is None:
        raise UnsafeTestDatabaseConfiguration(
            "Unable to verify the connected PostgreSQL server identity"
        )

    (
        database,
        username,
        server_address,
        port,
        schema,
        database_owned_by_user,
        schema_usage,
        schema_create,
        server_id,
        server_id_from_config,
    ) = row

    if database != target.database or username != target.username:
        raise UnsafeTestDatabaseConfiguration(
            "Connected database or user differs from the approved test target"
        )

    if port != target.port or not server_address:
        raise UnsafeTestDatabaseConfiguration(
            "Connected PostgreSQL server address or port could not be verified"
        )

    # Docker/NAT may give PostgreSQL a different server-side address from the
    # client URL host. Neither identity may be substituted for the other.
    if target.schema_mode == "existing-rollback" and not target.allowed_server_addresses:
        raise UnsafeTestDatabaseConfiguration("Existing rollback mode requires an explicit server-address allowlist")
    if target.allowed_server_addresses:
        if _exact_server_address(server_address) not in target.allowed_server_addresses:
            raise UnsafeTestDatabaseConfiguration("Connected PostgreSQL server address is not on the explicit allowlist")

    if database_owned_by_user is not True:
        raise UnsafeTestDatabaseConfiguration(
            "Disposable test database must be owned by the dedicated test user"
        )

    if schema != "public" or schema_usage is not True or schema_create is not True:
        raise UnsafeTestDatabaseConfiguration(
            "Disposable test connection must use the public schema with usage and create privileges"
        )

    if (
        server_id != target.server_id
        or server_id_from_config is not True
    ):
        raise UnsafeTestDatabaseConfiguration(
            "PostgreSQL server identity does not match its approved "
            "server configuration"
        )



def require_fixture_owned_cleanup_target(
    target: DisposablePostgresTarget,
    *,
    ownership: FixtureDatabaseOwnership | None,
) -> str:
    """Return a cleanup target only for a database the fixture itself created.

    Current integration fixtures use pre-provisioned databases and must not
    drop them. This check is for any future fixture that explicitly creates a
    database; a matching name alone is not sufficient without its creation
    record.
    """
    if (
        ownership is None
        or ownership._token is not _FIXTURE_OWNERSHIP_TOKEN
        or ownership.database != target.database
    ):
        raise UnsafeTestDatabaseConfiguration(
            "Database cleanup is allowed only for the database created by this fixture"
        )
    if target.database.casefold() in _DENIED_DATABASES:
        raise UnsafeTestDatabaseConfiguration("The application database is forbidden as a cleanup target")
    return ownership.database


def record_fixture_database_creation(
    target: DisposablePostgresTarget, *, created_database: str
) -> FixtureDatabaseOwnership:
    """Record a successful fixture-owned create operation for later cleanup."""
    if created_database != target.database:
        raise UnsafeTestDatabaseConfiguration(
            "Fixture-created database does not match the validated test target"
        )
    return FixtureDatabaseOwnership(created_database, _FIXTURE_OWNERSHIP_TOKEN)


def create_verified_test_engine(suite: str, environ: Mapping[str, str] | None = None) -> Engine:
    """Create an engine only after static target validation, then verify identity."""
    target = load_disposable_postgres_target(suite, environ)
    options = {"hide_parameters": True} if test_schema_mode(environ) == "existing-rollback" else {}
    engine = create_engine(target.url, pool_pre_ping=True, **options)
    try:
        with engine.connect() as connection:
            verify_disposable_connection(connection, target)
    except Exception:
        engine.dispose()
        raise
    return engine
