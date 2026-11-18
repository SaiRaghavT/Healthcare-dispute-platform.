from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response

from backend.app.core.human_auth import AuthPrincipal, HumanAuthError
from backend.app.modules.provider_preidr.api import auth as auth_api
from backend.app.modules.provider_preidr.schemas.auth import LoginRequest


@pytest.fixture(autouse=True)
def explicit_auth_settings_only(monkeypatch):
    from backend.app.core import human_auth
    monkeypatch.setattr(human_auth, "load_dotenv", lambda *args, **kwargs: False)


def _principal():
    now = datetime.now(timezone.utc)
    return AuthPrincipal(uuid4(), "person@example.com", "A Person", frozenset({"PROVIDER"}),
                         frozenset({"claim:view"}), True, now, now, uuid4())


def test_login_endpoint_sets_httponly_cookies_and_returns_no_tokens(monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "a" * 48)
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    monkeypatch.setattr(auth_api, "authenticate", lambda *_args: (_principal(), "refresh-secret", "csrf-secret", "jwt-secret", 600))
    request = SimpleNamespace(cookies={auth_api.LOGIN_CSRF_COOKIE: "valid-preauth"},
                              headers={"X-CSRF-Token": "valid-preauth"})
    monkeypatch.setattr(auth_api, "verify_login_csrf", lambda cookie, header: cookie == header == "valid-preauth")
    response = Response()

    result = auth_api.login_endpoint(LoginRequest(email="Person@Example.com", password="No value in API test"), request, response, object())

    assert result.user.email == "person@example.com"
    assert result.expires_in == 600
    assert "access_token" not in result.model_dump()
    assert "refresh_token" not in result.model_dump()
    cookies = response.headers.getlist("set-cookie")
    assert any("preidr_refresh=refresh-secret" in item and "httponly" in item.lower() for item in cookies)
    assert any("preidr_access=jwt-secret" in item and "httponly" in item.lower() for item in cookies)
    assert any("preidr_csrf=csrf-secret" in item and "httponly" not in item.lower() for item in cookies)


def test_login_csrf_failure_does_not_call_authentication(monkeypatch):
    called = False

    def should_not_authenticate(*_args):
        nonlocal called
        called = True
        raise AssertionError("authentication must not run without valid CSRF")

    monkeypatch.setattr(auth_api, "authenticate", should_not_authenticate)
    request = SimpleNamespace(cookies={auth_api.LOGIN_CSRF_COOKIE: "cookie"}, headers={"X-CSRF-Token": "other"})
    with pytest.raises(HTTPException) as error:
        auth_api.login_endpoint(LoginRequest(email="person@example.com", password="x"), request, Response(), object())
    assert error.value.status_code == 403
    assert not called


def test_failed_login_is_generic_and_never_returns_credentials(monkeypatch):
    def invalid_login(*_args):
        raise HumanAuthError("UNAUTHORIZED", "Email or password is incorrect.")

    monkeypatch.setattr(auth_api, "authenticate", invalid_login)
    monkeypatch.setattr(auth_api, "verify_login_csrf", lambda *_args: True)
    request = SimpleNamespace(cookies={auth_api.LOGIN_CSRF_COOKIE: "ok"}, headers={"X-CSRF-Token": "ok"})
    with pytest.raises(HTTPException) as error:
        auth_api.login_endpoint(LoginRequest(email="person@example.com", password="x"), request, Response(), object())
    assert error.value.status_code == 401
    assert error.value.detail == {"code": "UNAUTHORIZED", "message": "Email or password is incorrect."}


def test_auth_router_exposes_only_login_session_and_current_user_routes():
    paths = {route.path for route in auth_api.router.routes}
    assert paths == {
        "/api/v1/auth/login",
        "/api/v1/auth/csrf",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/auth/me/authorization",
    }
