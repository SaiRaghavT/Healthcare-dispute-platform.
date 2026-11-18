from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from backend.app.core import human_auth
from backend.app.core.human_auth import (
    AuthSettings,
    HumanAuthError,
    bootstrap_first_admin,
    hash_password,
    login,
    normalize_email,
    rotate_refresh_token,
    validate_password_strength,
    verify_csrf,
    verify_password,
)


def test_missing_credentials_rejected_without_database_configuration(monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient
    from backend.app.core import database
    app = FastAPI()

    @app.get("/protected")
    def protected(principal=Depends(human_auth.get_current_principal)):
        return {"user": str(principal.user_id)}

    def forbidden():
        pytest.fail("Missing credentials must not load database settings or open a session")

    monkeypatch.setattr(database, "get_session_factory", forbidden)
    with TestClient(app) as client:
        assert client.get("/protected").status_code == 401
from backend.app.modules.provider_preidr.models.auth import (
    AppAuthAuditEvent,
    AppRole,
    AppUser,
    AppUserRole,
    AppUserSession,
)


TEST_PASSWORD = "Correct-Horse9!Battery"


class _ScalarResult:
    def __init__(self, values=()):
        self.values = list(values)

    def scalars(self):
        return self

    def all(self):
        return self.values


class _FakeSession:
    """Minimal fake session; it never creates an engine or connects to a database."""

    def __init__(self, *, scalars=(), user=None, query_results=()):
        self.scalar_values = list(scalars)
        self.user = user
        self.query_results = list(query_results)
        self.added = []
        self.executed = []
        self.commits = 0
        self.rollbacks = 0

    def scalar(self, _statement):
        return self.scalar_values.pop(0) if self.scalar_values else None

    def get(self, model, _key):
        return self.user if model is AppUser else None

    def add(self, value):
        self.added.append(value)

    def flush(self):
        for value in self.added:
            if isinstance(value, AppUser) and value.user_id is None:
                value.user_id = uuid4()

    def execute(self, statement):
        self.executed.append(statement)
        if self.query_results:
            return _ScalarResult(self.query_results.pop(0))
        return _ScalarResult()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def _request():
    return SimpleNamespace(headers={"user-agent": "auth unit test"}, client=SimpleNamespace(host="127.0.0.1"))


def test_password_is_argon2id_hashed_and_verified():
    encoded = hash_password(TEST_PASSWORD)
    assert encoded.startswith("$argon2id$")
    assert encoded != TEST_PASSWORD
    assert verify_password(encoded, TEST_PASSWORD)
    assert not verify_password(encoded, "Wrong-Password9!")


@pytest.mark.parametrize("password", ["short", "alllowercase123!", "NoNumbers-Here!", "NoSymbolHere123"])
def test_password_policy_rejects_weak_passwords(password):
    with pytest.raises(ValueError):
        validate_password_strength(password)


def test_email_normalization_is_stable():
    assert normalize_email("  Test.User@Example.COM ") == "test.user@example.com"


def test_inactive_user_cannot_login_and_receives_generic_failure(monkeypatch):
    monkeypatch.setattr(human_auth, "auth_settings", lambda: AuthSettings("x" * 40, "test-issuer", 600, 14, False, "lax"))
    user = SimpleNamespace(user_id=uuid4(), email_normalized="inactive@example.com",
                           password_hash=hash_password(TEST_PASSWORD), is_active=False)
    fake = _FakeSession(scalars=[user])
    with pytest.raises(HumanAuthError) as error:
        login(fake, "inactive@example.com", TEST_PASSWORD, _request())
    assert error.value.message == "Email or password is incorrect."
    assert "LOGIN_FAILURE" in [row.event_type for row in fake.added if isinstance(row, AppAuthAuditEvent)]
    assert not any(isinstance(row, AppUserSession) for row in fake.added)


def test_csrf_requires_matching_cookie_header_and_session_hash():
    import hashlib

    token = "random-csrf-value"
    hashed = hashlib.sha256(token.encode()).hexdigest()
    assert verify_csrf(token, token, hashed)
    assert not verify_csrf(token, "different", hashed)
    assert not verify_csrf(token, token, "0" * 64)


def test_login_csrf_is_signed_and_double_submitted(monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "c" * 48)
    token = human_auth.create_login_csrf_token()
    assert human_auth.verify_login_csrf(token, token)
    assert not human_auth.verify_login_csrf(token, token + "x")
    issued, nonce, signature = token.split(".", 2)
    assert not human_auth.verify_login_csrf(issued + "." + nonce + "." + ("0" * len(signature)), token)


def test_refresh_rotates_token_and_retains_old_hash_for_reuse_detection(monkeypatch):
    now = datetime.now(timezone.utc)
    family_id = uuid4()
    user_id = uuid4()
    user = SimpleNamespace(user_id=user_id, email_normalized="provider@example.com", display_name="Provider",
                           is_active=True, created_at=now, last_login_at=now)
    old = AppUserSession(session_id=uuid4(), token_family_id=family_id, user_id=user_id,
                         refresh_token_hash=human_auth._refresh_hash("old-refresh"),
                         csrf_token_hash="csrf-hash", created_at=now,
                         expires_at=now + timedelta(days=2), revoked_at=None)
    fake = _FakeSession(scalars=[old], user=user, query_results=[[], []])
    monkeypatch.setattr(human_auth, "auth_settings", lambda: AuthSettings("x" * 40, "test-issuer", 600, 14, False, "lax"))
    monkeypatch.setattr(human_auth, "create_access_token", lambda *_args, **_kwargs: ("test-access", 600))

    principal, new_refresh, csrf, access, ttl = rotate_refresh_token(fake, "old-refresh", _request())

    new_session = next(row for row in fake.added if isinstance(row, AppUserSession))
    assert old.revoked_at is not None
    assert old.replaced_by_session_id == new_session.session_id
    assert new_session.token_family_id == family_id
    assert new_session.refresh_token_hash == human_auth._refresh_hash(new_refresh)
    assert new_refresh not in new_session.refresh_token_hash
    assert principal.user_id == user_id
    assert csrf and access == "test-access" and ttl == 600
    assert any(isinstance(row, AppAuthAuditEvent) and row.event_type == "REFRESH" for row in fake.added)
    assert fake.commits == 1


def test_reused_refresh_token_revokes_family_and_audits(monkeypatch):
    monkeypatch.setattr(human_auth, "auth_settings", lambda: AuthSettings("x" * 40, "test-issuer", 600, 14, False, "lax"))
    now = datetime.now(timezone.utc)
    family_id = uuid4()
    old = AppUserSession(session_id=uuid4(), token_family_id=family_id, user_id=uuid4(),
                         refresh_token_hash=human_auth._refresh_hash("already-used"),
                         csrf_token_hash="csrf-hash", created_at=now,
                         expires_at=now + timedelta(days=2), revoked_at=now - timedelta(seconds=1))
    fake = _FakeSession(scalars=[old])
    with pytest.raises(HumanAuthError) as error:
        rotate_refresh_token(fake, "already-used", _request())
    assert error.value.code == "UNAUTHORIZED"
    assert "REFRESH_REUSE_DETECTED" in [row.event_type for row in fake.added if isinstance(row, AppAuthAuditEvent)]
    statement = str(fake.executed[0])
    assert "token_family_id" in statement and "revoked_at" in statement
    assert fake.commits == 1


def test_expired_refresh_session_is_revoked(monkeypatch):
    monkeypatch.setattr(human_auth, "auth_settings", lambda: AuthSettings("x" * 40, "test-issuer", 600, 14, False, "lax"))
    now = datetime.now(timezone.utc)
    old = AppUserSession(session_id=uuid4(), token_family_id=uuid4(), user_id=uuid4(),
                         refresh_token_hash=human_auth._refresh_hash("expired-refresh"),
                         csrf_token_hash="csrf-hash", created_at=now - timedelta(days=5),
                         expires_at=now - timedelta(seconds=1), revoked_at=None)
    fake = _FakeSession(scalars=[old], user=SimpleNamespace(user_id=old.user_id, is_active=True))
    with pytest.raises(HumanAuthError):
        rotate_refresh_token(fake, "expired-refresh", _request())
    assert old.revoked_at is not None
    assert any(row.event_type == "SESSION_REVOKED" for row in fake.added if isinstance(row, AppAuthAuditEvent))


def test_permission_resolution_uses_persisted_rows_and_separates_roles():
    fake = _FakeSession(query_results=[["PROVIDER"], ["claim:view", "analysis:view"]])
    roles, permissions = human_auth.active_roles_and_permissions(fake, uuid4())
    assert roles == frozenset({"PROVIDER"})
    assert permissions == frozenset({"claim:view", "analysis:view"})
    rendered_queries = "\n".join(str(statement) for statement in fake.executed)
    assert "revoked_at IS NULL" in rendered_queries


def test_permission_dependency_denies_missing_permission():
    principal = SimpleNamespace(permissions=frozenset({"claim:view"}))
    assert human_auth.require_permission("claim:view")(principal) is principal
    with pytest.raises(HTTPException) as error:
        human_auth.require_permission("user:manage")(principal)
    assert error.value.status_code == 403


def test_current_principal_ignores_client_role_claims_and_rejects_revoked_family(monkeypatch):
    now = datetime.now(timezone.utc)
    user = SimpleNamespace(user_id=uuid4(), email_normalized="p@example.com", display_name="P",
                           is_active=True, created_at=now, last_login_at=now)
    family_id = uuid4()
    monkeypatch.setattr(human_auth, "decode_access_token", lambda _token: {
        "sub": str(user.user_id), "sid": str(family_id), "roles": ["ADMIN"], "permissions": ["role:assign"],
    })
    fake = _FakeSession(user=user, scalars=[None])
    request = SimpleNamespace(method="GET", cookies={}, headers={})
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="signed-token")
    with pytest.raises(HTTPException) as error:
        human_auth.get_current_principal(request, credentials, fake)
    assert error.value.status_code == 401


def test_current_principal_uses_database_roles_not_client_claims(monkeypatch):
    now = datetime.now(timezone.utc)
    user = SimpleNamespace(user_id=uuid4(), email_normalized="p@example.com", display_name="P",
                           is_active=True, created_at=now, last_login_at=now)
    family_id = uuid4()
    active_session = SimpleNamespace(session_id=uuid4(), csrf_token_hash="unused")
    monkeypatch.setattr(human_auth, "decode_access_token", lambda _token: {
        "sub": str(user.user_id), "sid": str(family_id), "roles": ["ADMIN"], "permissions": ["role:assign"],
    })
    fake = _FakeSession(user=user, scalars=[active_session], query_results=[["PROVIDER"], ["claim:view"]])
    request = SimpleNamespace(method="GET", cookies={}, headers={})
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="signed-token")
    principal = human_auth.get_current_principal(request, credentials, fake)
    assert principal.roles == frozenset({"PROVIDER"})
    assert principal.permissions == frozenset({"claim:view"})


def test_bootstrap_creates_initial_admin_without_printing_credentials():
    role = AppRole(role_id=uuid4(), code="ADMIN", description="Application administration")
    fake = _FakeSession(scalars=[role, None, None])
    user_id = bootstrap_first_admin(fake, "First.Admin@example.com", "First Admin", TEST_PASSWORD)
    user = next(row for row in fake.added if isinstance(row, AppUser))
    assignment = next(row for row in fake.added if isinstance(row, AppUserRole))
    assert user.user_id == user_id
    assert user.email_normalized == "first.admin@example.com"
    assert user.password_hash != TEST_PASSWORD and user.password_hash.startswith("$argon2id$")
    assert assignment.role_id == role.role_id and assignment.granted_by_user_id is None
    assert "INITIAL_ADMIN_BOOTSTRAP" in [row.event_type for row in fake.added if isinstance(row, AppAuthAuditEvent)]
    assert fake.commits == 1


def test_bootstrap_refuses_when_admin_exists():
    role = AppRole(role_id=uuid4(), code="ADMIN", description="Application administration")
    fake = _FakeSession(scalars=[role, uuid4()])
    with pytest.raises(RuntimeError, match="already exists"):
        bootstrap_first_admin(fake, "second@example.com", "Second Admin", TEST_PASSWORD)
    assert fake.added == []
    assert fake.rollbacks == 1


def test_access_token_validation_contract(monkeypatch):
    pytest.importorskip("jwt")
    now = datetime.now(timezone.utc)
    family_id, user_id = uuid4(), uuid4()
    monkeypatch.setenv("AUTH_JWT_SECRET", "t" * 48)
    monkeypatch.setenv("AUTH_JWT_ISSUER", "unit-test")
    monkeypatch.setenv("AUTH_ACCESS_TOKEN_TTL_SECONDS", "600")
    token, _ = human_auth.create_access_token(user_id, family_id, now=now)
    claims = human_auth.decode_access_token(token)
    assert claims["sub"] == str(user_id) and claims["sid"] == str(family_id)
    assert claims["iss"] == "unit-test" and claims["jti"]


def test_access_token_rejects_expired_signature_issuer_and_missing_claims(monkeypatch):
    jwt = pytest.importorskip("jwt")
    now = datetime.now(timezone.utc)
    user_id, family_id = uuid4(), uuid4()
    monkeypatch.setenv("AUTH_JWT_SECRET", "t" * 48)
    monkeypatch.setenv("AUTH_JWT_ISSUER", "unit-test")
    token, _ = human_auth.create_access_token(user_id, family_id, now=now - timedelta(hours=1))
    with pytest.raises(HumanAuthError):
        human_auth.decode_access_token(token)
    valid, _ = human_auth.create_access_token(user_id, family_id)
    monkeypatch.setenv("AUTH_JWT_ISSUER", "wrong-issuer")
    with pytest.raises(HumanAuthError):
        human_auth.decode_access_token(valid)
    monkeypatch.setenv("AUTH_JWT_ISSUER", "unit-test")
    with pytest.raises(HumanAuthError):
        human_auth.decode_access_token(valid[:-1] + ("a" if valid[-1] != "a" else "b"))
    incomplete = jwt.encode({"sub": str(user_id)}, "t" * 48, algorithm="HS256")
    with pytest.raises(HumanAuthError):
        human_auth.decode_access_token(incomplete)
