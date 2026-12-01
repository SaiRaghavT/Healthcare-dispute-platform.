"""No infrastructure startup, live connections, settings edits or role changes."""
from unittest.mock import Mock

from fastapi import HTTPException
from pydantic import SecretStr
import pytest
from sqlalchemy.exc import OperationalError

from app.modules.payer_preidr import py07_db
from app.modules.payer_preidr.config import settings
import py07_isolated_routing as routing


URL = "postgresql+psycopg://synthetic_runtime:synthetic@127.0.0.1:5433/py07_stage8e5_test"
IDENTITY = (routing.DATABASE, routing.HOST, routing.PORT,
            "synthetic_runtime", "synthetic_runtime", False, False, False, False, False)


@pytest.mark.parametrize("scheme", ["postgresql", "postgresql+psycopg"])
def test_explicit_isolated_target_is_allowed(scheme):
    url = routing.isolated_url(URL.replace("postgresql+psycopg", scheme))
    assert (url.host, url.port, url.database) == (routing.HOST, routing.PORT, routing.DATABASE)
    assert url.drivername == "postgresql+psycopg"


@pytest.mark.parametrize("value", [
    None, "", "not-a-url", "sqlite:///:memory:",
    URL.replace("127.0.0.1", "localhost"),
    URL.replace("127.0.0.1", "unapproved.example"),
    URL.replace("127.0.0.1", "[::1]"),
    URL.replace(":5433", ":5432"), URL.replace(":5433", ""),
    URL.replace("py07_stage8e5_test", "healthcare_dispute_db_1"),
    URL.replace("py07_stage8e5_test", "another_test_db"),
    URL.replace("synthetic_runtime:synthetic@", ""),
    URL.replace("synthetic_runtime:synthetic@", "%20:synthetic@"),
    URL.replace("+psycopg", "+asyncpg"),
    URL + "?host=127.0.0.1", URL + "?port=5432",
    URL + "?dbname=healthcare_dispute_db_1", URL + "?service=shared",
    URL + "?options=-csearch_path=public",
])
def test_unapproved_target_rejected_before_engine_creation(monkeypatch, value):
    engine = Mock()
    monkeypatch.setattr(routing, "create_engine", engine)
    with pytest.raises(ValueError, match="Unapproved isolated PY-07 test target") as error:
        routing.IsolatedSessionFactory(value)
    assert "synthetic" not in str(error.value)
    engine.assert_not_called()


def fake_factory(monkeypatch, identity=IDENTITY):
    engine, session = Mock(), Mock()
    session.execute.return_value.one.return_value = identity
    monkeypatch.setattr(routing, "create_engine", Mock(return_value=engine))
    monkeypatch.setattr(routing, "sessionmaker", Mock(return_value=Mock(return_value=session)))
    return routing.IsolatedSessionFactory(URL), engine, session


def test_restricted_session_verified_and_factory_disposed(monkeypatch):
    factory, engine, session = fake_factory(monkeypatch)
    engine.connect.assert_not_called()
    assert factory() is session
    session.close.assert_not_called()
    assert routing.create_engine.call_args.kwargs["hide_parameters"] is True
    assert routing.sessionmaker.call_args.kwargs["autoflush"] is False
    factory.dispose()
    engine.dispose.assert_called_once()


@pytest.mark.parametrize("column,value", [
    (0, "healthcare_dispute_db_1"), (1, "192.0.2.1"), (2, 5432),
    (3, "py07_owner"), (4, "administrator"),
    (5, True), (6, True), (7, True), (8, True), (9, True),
])
def test_server_identity_or_privileged_login_rejected_and_closed(monkeypatch, column, value):
    identity = list(IDENTITY)
    identity[column] = value
    factory, _, session = fake_factory(monkeypatch, identity)
    with pytest.raises(RuntimeError, match="Isolated PY-07 test connection rejected"):
        factory()
    session.close.assert_called_once()


def test_connection_errors_are_sanitized_and_closed(monkeypatch):
    factory, _, session = fake_factory(monkeypatch)
    session.execute.side_effect = OperationalError(URL, {}, Exception("private"))
    with pytest.raises(RuntimeError) as error:
        factory()
    assert URL not in str(error.value) and "private" not in str(error.value)
    session.close.assert_called_once()


@pytest.mark.parametrize("admin", [False, True])
def test_production_guard_still_rejects_isolated_target(monkeypatch, admin):
    name = "py07_grant_admin_database_url" if admin else "py07_database_url"
    monkeypatch.setattr(settings, name, SecretStr(URL))
    factory = Mock()
    monkeypatch.setattr(py07_db, "_session_factory", factory)
    with pytest.raises(HTTPException) as error:
        py07_db.open_py07_session(admin=admin)
    assert error.value.status_code == 503
    factory.assert_not_called()
