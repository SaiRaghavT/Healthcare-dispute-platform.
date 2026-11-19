from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.core.human_auth import get_current_principal
from backend.app.main import app
from backend.app.modules.provider_preidr.api import a02_claim_analysis as a02


STAGED_PATH = f"/api/v1/provider-preidr/claim-intakes/{uuid4()}/analysis"
CANONICAL_PATH = f"/api/v1/provider-preidr/dispute-claims/{uuid4()}/analysis"
ANALYSIS_PATH = f"/api/v1/provider-preidr/analysis/{uuid4()}"
ALL_ROUTES = [
    ("POST", STAGED_PATH, "analysis:execute"),
    ("POST", CANONICAL_PATH, "analysis:execute"),
    ("GET", ANALYSIS_PATH, "analysis:view"),
    ("GET", STAGED_PATH + "/latest", "analysis:view"),
    ("GET", CANONICAL_PATH + "/latest", "analysis:view"),
    ("GET", STAGED_PATH + "/history", "analysis:view"),
    ("GET", CANONICAL_PATH + "/history", "analysis:view"),
]


def _principal(*permissions, roles=()):
    return SimpleNamespace(user_id=uuid4(), permissions=frozenset(permissions), roles=frozenset(roles))


def _setup(monkeypatch, principal, *, membership=True):
    owner_id = UUID("05d4f2e3-5ca1-4c50-b374-848a41277c5c")
    monkeypatch.setattr(a02, "resolve_staged_claim_owner", lambda *_args, **_kwargs: owner_id)
    monkeypatch.setattr(a02, "resolve_canonical_claim_owner", lambda *_args, **_kwargs: owner_id)
    monkeypatch.setattr(a02, "resolve_analysis_owner", lambda *_args, **_kwargs: owner_id)
    monkeypatch.setattr(
        a02,
        "organization_membership_allows_a02",
        lambda _db, *, user_id, provider_organization_id, action: membership
        and provider_organization_id == owner_id,
    )
    # These tests isolate human auth and provider ownership. The canonical
    # production route also verifies A01 approval using SQL; bypass that
    # independent guard here so downstream reachability remains the assertion.
    monkeypatch.setattr(a02, "_verify_canonical_approval", lambda *_args: None)

    def downstream(*_args, **_kwargs):
        raise HTTPException(status_code=418, detail="authorized downstream reached")

    monkeypatch.setattr(a02, "run_a02_analysis_pipeline", downstream)
    monkeypatch.setattr(a02, "get_analysis_by_id", downstream)
    monkeypatch.setattr(a02, "get_latest_claim_analysis", downstream)
    monkeypatch.setattr(a02, "list_claim_analysis_history", downstream)
    monkeypatch.setattr(a02, "_record_failed_execution", lambda *_args, **_kwargs: None)

    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: Mock()
    app.dependency_overrides[get_current_principal] = lambda: principal
    return previous


@pytest.mark.parametrize("method,path,permission", ALL_ROUTES)
def test_all_a02_routes_require_their_global_permission(monkeypatch, method, path, permission):
    previous = _setup(monkeypatch, _principal("unrelated:permission"))
    try:
        with TestClient(app) as client:
            response = client.request(method, path)
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "INSUFFICIENT_PERMISSION"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("method,path,permission", ALL_ROUTES)
def test_all_a02_routes_authorize_owner_before_downstream(monkeypatch, method, path, permission):
    previous = _setup(monkeypatch, _principal(permission), membership=True)
    try:
        with TestClient(app) as client:
            response = client.request(method, path)
        assert response.status_code == 418
        assert response.json()["detail"] == "authorized downstream reached"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("method,path,permission", ALL_ROUTES)
def test_all_a02_routes_hide_claims_without_owner_membership(monkeypatch, method, path, permission):
    previous = _setup(monkeypatch, _principal(permission), membership=False)
    try:
        with TestClient(app) as client:
            response = client.request(method, path)
        assert response.status_code == 404
        assert response.json()["detail"] == "Claim analysis resource not found."
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("method,path,_permission", ALL_ROUTES)
def test_global_admin_without_provider_membership_is_denied(monkeypatch, method, path, _permission):
    previous = _setup(
        monkeypatch,
        _principal("analysis:view", "analysis:execute", roles=("ADMIN",)),
        membership=False,
    )
    try:
        with TestClient(app) as client:
            response = client.request(method, path)
        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("method,path,_permission", ALL_ROUTES)
def test_missing_human_credentials_returns_401(monkeypatch, method, path, _permission):
    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: object()
    try:
        with TestClient(app) as client:
            response = client.request(method, path)
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("method,path,_permission", ALL_ROUTES)
def test_invalid_human_session_returns_401(monkeypatch, method, path, _permission):
    def invalid_session():
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    previous = _setup(monkeypatch, _principal("analysis:view", "analysis:execute"))
    app.dependency_overrides[get_current_principal] = invalid_session
    try:
        with TestClient(app) as client:
            response = client.request(method, path)
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


def test_unauthorized_execute_does_not_reach_analysis_or_audit(monkeypatch):
    principal = _principal("analysis:execute")
    previous = _setup(monkeypatch, principal, membership=False)
    pipeline_calls = []
    audit_calls = []
    monkeypatch.setattr(
        a02, "run_a02_analysis_pipeline", lambda **kwargs: pipeline_calls.append(kwargs)
    )
    monkeypatch.setattr(
        a02, "record_business_audit_event", lambda *args, **kwargs: audit_calls.append(kwargs)
    )
    try:
        with TestClient(app) as client:
            response = client.post(STAGED_PATH)
        assert response.status_code == 404
        assert pipeline_calls == []
        assert audit_calls == []
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize(
    "path,expected_resource_type",
    [
        (STAGED_PATH, "STAGED_CLAIM"),
        (CANONICAL_PATH, "DISPUTE_CLAIM"),
    ],
)
def test_execution_audit_context_uses_verified_owner_not_request_body(
    monkeypatch, path, expected_resource_type
):
    principal = _principal("analysis:execute")
    previous = _setup(monkeypatch, principal, membership=True)
    captured = {}

    def capture(_db, *, context, **_kwargs):
        captured["context"] = context
        raise HTTPException(status_code=418, detail="authorized context captured")

    monkeypatch.setattr(a02, "_run_execution_with_audit", capture)
    try:
        with TestClient(app) as client:
            response = client.post(
                path,
                json={"organization_id": str(uuid4()), "payer_organization_id": str(uuid4())},
            )
        assert response.status_code == 418
        context = captured["context"]
        assert context.user_id == principal.user_id
        assert str(context.organization_id) == "05d4f2e3-5ca1-4c50-b374-848a41277c5c"
        assert context.resource_type.value == expected_resource_type
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
