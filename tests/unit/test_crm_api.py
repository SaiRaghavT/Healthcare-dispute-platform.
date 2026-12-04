from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.llm.llm_config import LLMConfig
from backend.app.main import _resolve_cors_origins, app


TEST_ORGANIZATION_ID = UUID("00000000-0000-0000-0000-000000000001")


def _actor():
    return AuthenticatedActor(
        issuer="https://test-identity.example",
        subject="crm-test-reviewer",
        organization_id=TEST_ORGANIZATION_ID,
        role=Role.REVIEWER,
    )


def test_crm_dispute_list_returns_tenant_scoped_persisted_workflow_summary():
    app.dependency_overrides[get_current_actor] = _actor
    expected = [{
        "id": "PD-CRM-1",
        "claimId": "CLM-CRM-1",
        "provider": "Example Provider",
        "member": "Example Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-10-16",
        "deadline": "2027-01-01",
        "assignedUser": "Reviewer",
        "amount": "100.00",
        "billedAmount": "500.00",
        "allowedAmount": "400.00",
        "paidAmount": "350.00",
        "adjustments": "50.00",
        "memberResponsibility": "0.00",
        "reason": "Payment review",
        "currentStage": "Pre-IDR Review",
        "status": "PENDING_REVIEW",
        "priority": "Normal",
        "claimType": "PROFESSIONAL",
        "placeOfService": "11",
        "claimReviewComplete": False,
        "claimRecordId": "00000000-0000-0000-0000-000000000088",
        "workflowId": "00000000-0000-0000-0000-000000000099",
        "workflowStatus": "COMPLETED",
        "agentStatus": {"PY-01": "COMPLETED"},
    }]
    try:
        with patch(
            "backend.app.api.crm.dispute_repository.list_crm_disputes",
            return_value=expected,
        ) as list_disputes, patch(
            "backend.app.api.crm.crm_repository.get_handed_over_dispute_ids",
            return_value=set(),
        ):
            response = TestClient(app).get(
                "/api/payer-crm/disputes?limit=25&offset=5"
            )

        assert response.status_code == 200
        assert response.json() == {
            "disputes": [{**expected[0], "handedOverToCrm": False}],
            "limit": 25,
            "offset": 5,
            "has_more": False,
        }
        list_disputes.assert_called_once_with(
            str(TEST_ORGANIZATION_ID), limit=25, offset=5
        )
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_dispute_list_fails_closed_on_database_error():
    app.dependency_overrides[get_current_actor] = _actor
    try:
        with patch(
            "backend.app.api.crm.dispute_repository.list_crm_disputes",
            side_effect=RuntimeError("sensitive database details"),
        ):
            response = TestClient(app).get("/api/payer-crm/disputes")
        assert response.status_code == 503
        assert response.json()["detail"] == "CRM disputes are temporarily unavailable."
        assert "sensitive" not in response.text
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_dispute_list_rejects_out_of_range_page_size():
    app.dependency_overrides[get_current_actor] = _actor
    try:
        response = TestClient(app).get("/api/payer-crm/disputes?limit=201")
        assert response.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_llm_status_never_returns_api_key():
    app.dependency_overrides[get_current_actor] = _actor
    config = LLMConfig(
        enabled=True,
        provider="mock",
        model="mock-preidr-v1",
        api_key="test-secret-key",
    )
    try:
        with patch("backend.app.api.crm.get_llm_config", return_value=config):
            response = TestClient(app).get("/api/payer-crm/llm-status")
        assert response.status_code == 200
        assert response.json()["status"] == "configured"
        assert response.json()["key_configured"] is True
        assert "test-secret-key" not in response.text
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_llm_status_reports_missing_provider_key_without_leaking_it():
    app.dependency_overrides[get_current_actor] = _actor
    config = LLMConfig(
        enabled=True,
        provider="openai",
        model="supported-model",
        api_key=None,
    )
    try:
        with patch("backend.app.api.crm.get_llm_config", return_value=config):
            response = TestClient(app).get("/api/payer-crm/llm-status")
        assert response.status_code == 200
        assert response.json()["status"] == "invalid"
        assert response.json()["key_configured"] is False
        assert "api_key" not in response.text.lower()
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_public_oidc_client_config_exposes_public_client_and_api_audience_only():
    with patch(
        "backend.app.api.auth_config._oidc_configuration",
        return_value=("https://identity.example/tenant", "payer-crm-spa", "https://identity.example/keys"),
    ), patch.dict("os.environ", {"OIDC_CLIENT_ID": "payer-crm-spa"}):
        response = TestClient(app).get("/api/auth/config")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "authority": "https://identity.example/tenant",
        "client_id": "payer-crm-spa",
    }
    assert "keys" not in response.text


def test_oidc_client_config_requires_explicit_spa_client_id():
    with patch(
        "backend.app.api.auth_config._oidc_configuration",
        return_value=("https://identity.example/tenant", "api-resource", "https://identity.example/keys"),
    ), patch.dict("os.environ", {}, clear=True):
        response = TestClient(app).get("/api/auth/config")

    assert response.status_code == 200
    assert response.json() == {"status": "unavailable"}


def test_public_oidc_client_config_reports_unavailable_without_leaking_details():
    from fastapi import HTTPException

    with patch(
        "backend.app.api.auth_config._oidc_configuration",
        side_effect=HTTPException(status_code=503, detail="private configuration detail"),
    ):
        response = TestClient(app).get("/api/auth/config")

    assert response.status_code == 200
    assert response.json() == {"status": "unavailable"}
    assert "private configuration detail" not in response.text


def test_development_cors_allows_only_the_local_crm_origin():
    from backend.app.main import app

    cors = next(middleware for middleware in app.user_middleware if middleware.cls.__name__ == "CORSMiddleware")
    assert set(cors.kwargs["allow_origins"]) == {
        "http://127.0.0.1:5180",
        "http://localhost:5180",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:5175",
        "http://localhost:5175",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    }
    assert "*" not in cors.kwargs["allow_origins"]


def test_empty_cors_configuration_is_loopback_only_in_development():
    origins = _resolve_cors_origins("", production=False)

    assert set(origins) == {
        "http://127.0.0.1:5180",
        "http://localhost:5180",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:5175",
        "http://localhost:5175",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    }
    assert "https://attacker.example" not in origins


def test_empty_cors_configuration_allows_no_origins_in_production():
    assert _resolve_cors_origins("", production=True) == []


def test_wildcard_cors_configuration_is_rejected():
    with pytest.raises(RuntimeError, match="explicit origins"):
        _resolve_cors_origins("*", production=True)


def test_dev_demo_session_issues_local_oidc_admin_token_in_local_or_development():
    import jwt
    from scripts.dev_oidc_server import ROLE_SUBJECTS, load_or_create_keypair

    private_key, _ = load_or_create_keypair()
    public_key = private_key.public_key()
    for env_name in ("development", "local"):
        with patch.dict(
            "os.environ",
            {
                "APP_ENV": env_name,
                "OIDC_ISSUER": "http://127.0.0.1:8081",
                "OIDC_AUDIENCE": "healthcare-dispute-api",
                "OIDC_JWKS_URL": "http://127.0.0.1:8081/.well-known/jwks.json",
            },
            clear=False,
        ):
            response = TestClient(app).post("/api/auth/dev-demo-session")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["token_type"] == "Bearer"
        assert payload["role"] == "admin"
        claims = jwt.decode(
            payload["access_token"],
            public_key,
            algorithms=["RS256"],
            issuer="http://127.0.0.1:8081",
            audience="healthcare-dispute-api",
        )
        assert claims["sub"] == ROLE_SUBJECTS["admin"]


def test_dev_demo_session_rejected_outside_development_and_for_non_loopback():
    for disallowed_env in ("", "staging", "production", "test"):
        with patch.dict(
            "os.environ",
            {
                "APP_ENV": disallowed_env,
                "OIDC_ISSUER": "http://127.0.0.1:8081",
                "OIDC_AUDIENCE": "healthcare-dispute-api",
                "OIDC_JWKS_URL": "http://127.0.0.1:8081/.well-known/jwks.json",
            },
            clear=False,
        ):
            response = TestClient(app).post("/api/auth/dev-demo-session")
        assert response.status_code == 403

    with patch.dict(
        "os.environ",
        {
            "APP_ENV": "development",
            "OIDC_ISSUER": "https://identity.example/tenant",
            "OIDC_AUDIENCE": "healthcare-dispute-api",
            "OIDC_JWKS_URL": "https://identity.example/keys",
        },
        clear=False,
    ):
        non_loopback_resp = TestClient(app).post("/api/auth/dev-demo-session")
    assert non_loopback_resp.status_code == 403


def test_dev_login_validates_env_credentials_and_rejects_outside_development():
    import json
    import jwt
    from scripts.dev_oidc_server import ROLE_SUBJECTS, load_or_create_keypair

    _, jwk = load_or_create_keypair()
    public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
    test_secret = "unit-test-ephemeral-secret"

    with patch.dict(
        "os.environ",
        {
            "APP_ENV": "development",
            "OIDC_ISSUER": "http://127.0.0.1:8081",
            "OIDC_AUDIENCE": "healthcare-dispute-api",
            "OIDC_JWKS_URL": "http://127.0.0.1:8081/.well-known/jwks.json",
            "DEV_LOGIN_USERNAME": "payer-admin",
            "DEV_LOGIN_PASSWORD": test_secret,
            "DEV_LOGIN_USERS_JSON": json.dumps({"payer-analyst": {"password": test_secret, "role": "analyst"}}),
        },
        clear=False,
    ):
        client = TestClient(app)
        ok_resp = client.post("/api/auth/dev-login", json={"username": "payer-admin", "password": test_secret})
        assert ok_resp.status_code == 200
        claims = jwt.decode(ok_resp.json()["access_token"], public_key, algorithms=["RS256"], audience="healthcare-dispute-api")
        assert claims["sub"] == ROLE_SUBJECTS["admin"]

        analyst_resp = client.post("/api/auth/dev-login", json={"username": "payer-analyst", "password": test_secret})
        assert analyst_resp.status_code == 200
        analyst_claims = jwt.decode(analyst_resp.json()["access_token"], public_key, algorithms=["RS256"], audience="healthcare-dispute-api")
        assert analyst_claims["sub"] == ROLE_SUBJECTS["analyst"]

        bad_resp = client.post("/api/auth/dev-login", json={"username": "payer-admin", "password": "wrong-password"})
        assert bad_resp.status_code == 401
        assert bad_resp.json()["detail"] == "Invalid username or password. Please try again."

    with patch.dict(
        "os.environ",
        {
            "APP_ENV": "production",
            "OIDC_ISSUER": "http://127.0.0.1:8081",
            "OIDC_AUDIENCE": "healthcare-dispute-api",
            "OIDC_JWKS_URL": "http://127.0.0.1:8081/.well-known/jwks.json",
            "DEV_LOGIN_USERNAME": "payer-admin",
            "DEV_LOGIN_PASSWORD": test_secret,
        },
        clear=False,
    ):
        prod_resp = TestClient(app).post("/api/auth/dev-login", json={"username": "payer-admin", "password": test_secret})
        assert prod_resp.status_code == 403


def test_application_level_authorization_enforces_preidr_vs_crm_separation():
    client = TestClient(app)

    def _override(role: Role):
        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            issuer="https://test-identity.example",
            subject=f"user-{role.value.lower()}",
            organization_id=TEST_ORGANIZATION_ID,
            role=role,
        )

    try:
        # 1. DISPUTE_ANALYST: Pre-IDR only (has app:preidr, lacks app:crm -> 403 on CRM cases)
        _override(Role.DISPUTE_ANALYST)
        me_analyst = client.get("/api/payer-crm/me")
        assert me_analyst.status_code == 200
        assert "app:preidr" in me_analyst.json()["permissions"]
        assert "app:crm" not in me_analyst.json()["permissions"]
        assert client.get("/api/payer-crm/cases").status_code == 403
        assert client.get("/api/payer-crm/cases/PD-ANY").status_code == 403

        # 2. REVIEWER & READ_ONLY_AUDITOR: CRM only (has app:crm, lacks app:preidr -> 403 on Pre-IDR execution & handover)
        for crm_only_role in (Role.REVIEWER, Role.READ_ONLY_AUDITOR):
            _override(crm_only_role)
            me_crm = client.get("/api/payer-crm/me")
            assert me_crm.status_code == 200
            assert "app:crm" in me_crm.json()["permissions"]
            assert "app:preidr" not in me_crm.json()["permissions"]
            assert client.post("/api/payer-crm/cases/PD-ANY/handoff").status_code == 403
            wf_resp = client.post(
                "/api/payer-preidr/workflows/run",
                data={"dispute": "{}"},
                files={"file": ("eob.txt", b"EOB", "text/plain")},
            )
            assert wf_resp.status_code == 403

        # 3. PAYER_ADMINISTRATOR: authorized for both applications
        _override(Role.PAYER_ADMINISTRATOR)
        me_admin = client.get("/api/payer-crm/me")
        assert me_admin.status_code == 200
        assert "app:preidr" in me_admin.json()["permissions"]
        assert "app:crm" in me_admin.json()["permissions"]
    finally:
        app.dependency_overrides.clear()
