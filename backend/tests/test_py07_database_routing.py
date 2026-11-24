"""Dedicated routing tests; no live PostgreSQL connections or shared writes."""
from datetime import datetime, timezone
from unittest.mock import Mock

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.modules.payer_preidr import db as legacy_db, py07_db
from app.modules.payer_preidr.config import Settings, settings
from app.modules.payer_preidr.main import app
from app.modules.payer_preidr.py07_api import py07_app
from app.modules.payer_preidr.py07_execution_service import PY07ExecutionContext, execute_controlled_py07
from py07_test_identity import create_access_token, configure_identity
from test_py07_secure_api import api_db, ACTOR, CASE, PREFIX, headers, counts
from test_py07_controlled_execution import base_request


URL = "postgresql+psycopg://synthetic:synthetic@localhost:5432/healthcare_dispute_db_1"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    configure_identity(monkeypatch)
    monkeypatch.setattr(settings, "py07_database_url", None)
    monkeypatch.setattr(settings, "jwt_secret", "synthetic-test-key-not-a-real-production-credential")


def configure(monkeypatch, value=URL):
    monkeypatch.setattr(settings, "py07_database_url", SecretStr(value))


@pytest.mark.parametrize("value", [None, "", "not-a-url", "sqlite:///:memory:",
    URL.replace("healthcare_dispute_db_1", "healthcare_dispute_db"),
    URL.replace("localhost", "unapproved.example"), URL.replace(":5432/", ":5433/"),
    URL + "?host=unapproved.example", URL + "?options=-csearch_path=public",
    URL.replace("synthetic:synthetic@", ""), URL.replace("+psycopg", "+asyncpg")])
def test_missing_invalid_or_unapproved_configuration_never_opens_engine(monkeypatch, value):
    configure(monkeypatch, value) if value is not None else None
    factory = Mock(side_effect=AssertionError("Must not open a connection"))
    monkeypatch.setattr(py07_db, "_session_factory", factory)
    with pytest.raises(HTTPException) as error:
        py07_db.open_py07_session()
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "py07_database_unavailable"
    assert "synthetic" not in str(error.value.detail)
    factory.assert_not_called()


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_explicit_approved_targets_are_accepted(monkeypatch, host):
    configure(monkeypatch, URL.replace("localhost", host))
    url = py07_db._configured_url()
    assert url.database == "healthcare_dispute_db_1" and url.drivername == "postgresql+psycopg"


def test_setting_is_optional_and_redacted(monkeypatch):
    monkeypatch.delenv("PY07_DATABASE_URL", raising=False)
    original = Settings(_env_file=None, database_url="sqlite://", jwt_secret="synthetic")
    assert original.py07_database_url is None
    monkeypatch.setenv("PY07_DATABASE_URL", URL)
    configured = Settings(_env_file=None, database_url="sqlite://", jwt_secret="synthetic")
    assert configured.py07_database_url.get_secret_value() == URL
    assert URL not in repr(configured)
    assert "synthetic@" not in configured.model_dump_json()


def test_dedicated_factory_is_lazy_cached_and_separate(monkeypatch):
    configure(monkeypatch)
    creator = Mock()
    builder = Mock(return_value=Mock())
    # Use the uncached implementation to avoid leaving fake entries in production cache.
    monkeypatch.setattr(py07_db, "create_engine", creator)
    monkeypatch.setattr(py07_db, "sessionmaker", builder)
    factory = py07_db._session_factory.__wrapped__(py07_db._configured_url())
    assert factory is builder.return_value
    assert creator.call_args.args[0].database == "healthcare_dispute_db_1"
    assert creator.call_args.kwargs["pool_pre_ping"] is True
    assert builder.call_args.kwargs["autoflush"] is False
    assert builder.call_args.kwargs["bind"] is not legacy_db.engine
    creator.return_value.connect.assert_not_called()


def fake_session(monkeypatch):
    configure(monkeypatch)
    session = Mock()
    session.execute.return_value.scalar.return_value = py07_db.DATABASE
    monkeypatch.setattr(py07_db, "_session_factory", Mock(return_value=Mock(return_value=session)))
    return session


def test_dependency_closes_session_on_success(monkeypatch):
    session = fake_session(monkeypatch)
    dependency = py07_db.get_py07_db()
    assert next(dependency) is session
    assert str(session.execute.call_args.args[0]) == "SELECT current_database()"
    dependency.close()
    session.close.assert_called_once()


def test_dependency_closes_session_on_handler_failure(monkeypatch):
    session = fake_session(monkeypatch)
    dependency = py07_db.get_py07_db()
    next(dependency)
    with pytest.raises(RuntimeError, match="synthetic handler failure"):
        dependency.throw(RuntimeError("synthetic handler failure"))
    session.close.assert_called_once()


def test_actual_database_mismatch_is_rejected_and_closed(monkeypatch):
    session = fake_session(monkeypatch)
    session.execute.return_value.scalar.return_value = "another_database"
    with pytest.raises(HTTPException) as error:
        py07_db.open_py07_session()
    assert error.value.status_code == 503
    session.close.assert_called_once()


def test_connection_failure_is_sanitized_and_session_closed(monkeypatch):
    session = fake_session(monkeypatch)
    session.execute.side_effect = OperationalError("synthetic secret SQL", {}, Exception(URL))
    with pytest.raises(HTTPException) as error:
        py07_db.open_py07_session()
    assert error.value.status_code == 503
    assert URL not in str(error.value.detail)
    session.close.assert_called_once()


def test_engine_construction_failure_is_sanitized(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setattr(py07_db, "_session_factory", Mock(side_effect=OperationalError(URL, {}, Exception(URL))))
    with pytest.raises(HTTPException) as error:
        py07_db.open_py07_session()
    assert error.value.status_code == 503 and URL not in str(error.value.detail)


def test_legacy_override_cannot_supply_py07_and_legacy_health_stays_available():
    session = Mock()
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[legacy_db.get_db] = lambda: session
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            assert client.get("/api/v1/health").json() == {"status": "ok", "database": "connected"}
            response = client.get(f"{PREFIX}/assessments/{CASE}", headers=headers())
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "py07_database_unavailable"
            assert client.get(f"{PREFIX}/assessments/{CASE}").status_code == 401
        session.execute.assert_called_once()  # Only the legacy health request.
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_governed_default_fails_closed_without_configuration():
    context = PY07ExecutionContext(token=create_access_token(ACTOR))
    assert context.session_factory is py07_db.open_py07_session
    with pytest.raises(HTTPException) as error:
        execute_controlled_py07(base_request(), mode="GOVERNED", context=context, idempotency_key="routing")
    assert error.value.status_code == 503
    assert execute_controlled_py07(base_request()).persisted is None


def install_isolated_factory(monkeypatch, engine):
    configure(monkeypatch)
    class IsolatedSession(Session):
        def execute(self, statement, *args, **kwargs):
            if str(statement) == "SELECT current_database()":
                return Mock(scalar=lambda: py07_db.DATABASE)
            return super().execute(statement, *args, **kwargs)
    monkeypatch.setattr(py07_db, "_session_factory", lambda url: lambda: IsolatedSession(engine, autoflush=False))


def test_api_and_governed_default_use_dedicated_factory_for_persistence(api_db, monkeypatch):
    client, engine = api_db
    install_isolated_factory(monkeypatch, engine)
    # Exercise the real route dependency, rather than the shared API fixture override.
    py07_app.dependency_overrides.pop(py07_db.get_py07_db)
    response = client.post(f"{PREFIX}/disputes/{CASE}/assessments", json={}, headers=headers("route-1"))
    assert response.status_code == 201
    context = PY07ExecutionContext(token=create_access_token(ACTOR), clock=lambda: datetime.now(timezone.utc))
    result = execute_controlled_py07(base_request(), mode="GOVERNED", context=context, idempotency_key="route-2")
    assert result.persisted.assessment.assessment_id == base_request().assessment_id
    assert counts(engine)[0] == 2


def test_api_connection_failure_has_structured_503(monkeypatch):
    session = fake_session(monkeypatch)
    session.execute.side_effect = OperationalError("private", {}, Exception(URL))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(f"{PREFIX}/assessments/{CASE}", headers=headers())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "py07_database_unavailable"
    assert URL not in response.text


def test_py07_routes_have_no_legacy_dependency():
    for route in py07_app.routes:
        if hasattr(route, "dependant"):
            calls = {dependency.call for dependency in route.dependant.dependencies}
            assert legacy_db.get_db not in calls
            expected = py07_db.get_py07_admin_db if route.endpoint.__name__ in {"grants","provision_grant","revoke_grant"} else py07_db.get_py07_db
            assert expected in calls
