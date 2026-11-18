"""Deterministic application human authentication and permission checks."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from backend.app.core.database import ENV_FILE, get_db
from backend.app.modules.provider_preidr.models.auth import (
    AppAuthAuditEvent,
    AppPermission,
    AppRole,
    AppRolePermission,
    AppUser,
    AppUserRole,
    AppUserSession,
)


PASSWORD_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
PASSWORD_POLICY = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^A-Za-z\d]).{12,1024}$", re.DOTALL)
JWT_ALGORITHM = "HS256"
JWT_ISSUER_DEFAULT = "provider-preidr"
bearer_scheme = HTTPBearer(auto_error=False)


class HumanAuthError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 401):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class AuthSettings:
    jwt_secret: str
    issuer: str
    access_ttl_seconds: int
    refresh_ttl_days: int
    cookie_secure: bool
    cookie_samesite: str


@dataclass(frozen=True)
class AuthPrincipal:
    user_id: UUID
    email: str
    display_name: str
    roles: frozenset[str]
    permissions: frozenset[str]
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
    token_family_id: UUID


def auth_settings() -> AuthSettings:
    load_dotenv(ENV_FILE)
    secret = os.getenv("AUTH_JWT_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError("AUTH_JWT_SECRET must be configured with at least 32 bytes.")
    issuer = os.getenv("AUTH_JWT_ISSUER", JWT_ISSUER_DEFAULT).strip()
    if not issuer:
        raise RuntimeError("AUTH_JWT_ISSUER must not be empty.")
    try:
        access_ttl = int(os.getenv("AUTH_ACCESS_TOKEN_TTL_SECONDS", "600"))
        refresh_days = int(os.getenv("AUTH_REFRESH_TOKEN_TTL_DAYS", "14"))
    except ValueError as exc:
        raise RuntimeError("Authentication token lifetimes must be integers.") from exc
    if not 60 <= access_ttl <= 3600 or not 1 <= refresh_days <= 90:
        raise RuntimeError("Authentication token lifetime is outside the supported range.")
    production = os.getenv("APP_ENV", "development").strip().lower() == "production"
    secure_value = os.getenv("AUTH_COOKIE_SECURE")
    normalized_secure = secure_value.strip().lower() if secure_value is not None else None
    if normalized_secure not in {None, "1", "true", "yes", "0", "false", "no"}:
        raise RuntimeError("AUTH_COOKIE_SECURE must be a boolean value.")
    cookie_secure = production if normalized_secure is None else normalized_secure in {"1", "true", "yes"}
    if production and not cookie_secure:
        raise RuntimeError("AUTH_COOKIE_SECURE must be enabled in production.")
    samesite = os.getenv("AUTH_COOKIE_SAMESITE", "lax").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        raise RuntimeError("AUTH_COOKIE_SAMESITE must be Lax, Strict, or None.")
    if samesite == "none" and not cookie_secure:
        raise RuntimeError("SameSite=None cookies require Secure cookies.")
    return AuthSettings(secret, issuer, access_ttl, refresh_days, cookie_secure, samesite)


def normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if len(normalized) > 320 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized):
        raise ValueError("A valid email address is required.")
    return normalized


def validate_password_strength(password: str) -> None:
    if len(password) > 1024 or not PASSWORD_POLICY.fullmatch(password):
        raise ValueError("Password must be at least 12 characters and include upper, lower, numeric, and symbol characters.")


def hash_password(password: str) -> str:
    validate_password_strength(password)
    return PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _refresh_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _csrf_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_csrf(cookie_value: str | None, header_value: str | None, stored_hash: str | None) -> bool:
    if not cookie_value or not header_value or not stored_hash:
        return False
    return hmac.compare_digest(cookie_value, header_value) and hmac.compare_digest(_csrf_hash(cookie_value), stored_hash)


def create_login_csrf_token() -> str:
    settings = auth_settings()
    issued_at = str(int(time.time()))
    nonce = secrets.token_urlsafe(32)
    signature = hmac.new(settings.jwt_secret.encode(), f"login-csrf:{issued_at}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return f"{issued_at}.{nonce}.{signature}"


def verify_login_csrf(cookie_value: str | None, header_value: str | None) -> bool:
    if not cookie_value or not header_value or not hmac.compare_digest(cookie_value, header_value):
        return False
    try:
        issued_at, nonce, signature = cookie_value.split(".", 2)
        issued_at_int = int(issued_at)
    except ValueError:
        return False
    age = int(time.time()) - issued_at_int
    if age < 0 or age > 600:
        return False
    expected = hmac.new(auth_settings().jwt_secret.encode(), f"login-csrf:{issued_at}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return bool(nonce) and hmac.compare_digest(signature, expected)


def create_access_token(user_id: UUID, token_family_id: UUID, *, now: datetime | None = None) -> tuple[str, int]:
    import jwt

    settings = auth_settings()
    issued = now or datetime.now(timezone.utc)
    expiration = issued + timedelta(seconds=settings.access_ttl_seconds)
    token = jwt.encode(
        {"sub": str(user_id), "sid": str(token_family_id), "iat": issued, "exp": expiration, "jti": str(uuid4()), "iss": settings.issuer},
        settings.jwt_secret,
        algorithm=JWT_ALGORITHM,
    )
    return token, settings.access_ttl_seconds


def decode_access_token(token: str, *, now: datetime | None = None) -> dict:
    import jwt

    del now  # PyJWT enforces exp against UTC; injectable time is used in service-level expiry tests.
    settings = auth_settings()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[JWT_ALGORITHM],
            issuer=settings.issuer,
            options={"require": ["sub", "iat", "exp", "jti", "iss", "sid"]},
        )
        UUID(claims["sub"])
        UUID(claims["sid"])
        UUID(claims["jti"])
        if not isinstance(claims["iat"], int) or not isinstance(claims["exp"], int):
            raise jwt.InvalidTokenError("Invalid timestamps")
        return claims
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise HumanAuthError("UNAUTHORIZED", "A valid access token is required.") from exc


def _audit(db: Session, event_type: str, *, user_id: UUID | None = None, session_id: UUID | None = None, request: Request | None = None, details: dict | None = None) -> None:
    db.add(AppAuthAuditEvent(
        user_id=user_id,
        session_id=session_id,
        event_type=event_type,
        ip_address=request.client.host if request and request.client else None,
        user_agent=(request.headers.get("user-agent", "")[:512] or None) if request else None,
        details=details or {},
    ))


def active_roles_and_permissions(db: Session, user_id: UUID) -> tuple[frozenset[str], frozenset[str]]:
    role_rows = db.execute(
        select(AppRole.code)
        .join(AppUserRole, AppUserRole.role_id == AppRole.role_id)
        .where(AppUserRole.user_id == user_id, AppUserRole.revoked_at.is_(None))
    ).scalars().all()
    permission_rows = db.execute(
        select(AppPermission.code)
        .join(AppRolePermission, AppRolePermission.permission_id == AppPermission.permission_id)
        .join(AppUserRole, AppUserRole.role_id == AppRolePermission.role_id)
        .where(AppUserRole.user_id == user_id, AppUserRole.revoked_at.is_(None), AppRolePermission.revoked_at.is_(None))
    ).scalars().all()
    return frozenset(role_rows), frozenset(permission_rows)


def principal_for_user(db: Session, user: AppUser, family_id: UUID) -> AuthPrincipal:
    roles, permissions = active_roles_and_permissions(db, user.user_id)
    return AuthPrincipal(user.user_id, user.email_normalized, user.display_name, roles, permissions, user.is_active, user.created_at, user.last_login_at, family_id)


def assign_application_role(db: Session, *, actor_user_id: UUID, target_user_id: UUID, role_code: str) -> UUID:
    """Assign an existing role after a persisted role:assign check; retain revocation history."""
    actor = db.get(AppUser, actor_user_id)
    _, permissions = active_roles_and_permissions(db, actor_user_id)
    if actor is None or not actor.is_active or "role:assign" not in permissions:
        raise HumanAuthError("INSUFFICIENT_PERMISSION", "Role assignment permission is required.", 403)
    target = db.get(AppUser, target_user_id)
    role = db.scalar(select(AppRole).where(AppRole.code == role_code))
    if target is None or role is None:
        raise ValueError("Target user or application role was not found.")
    if db.scalar(select(AppUserRole.assignment_id).where(AppUserRole.user_id == target_user_id, AppUserRole.role_id == role.role_id, AppUserRole.revoked_at.is_(None))) is not None:
        raise ValueError("The user already has this active role.")
    assignment = AppUserRole(user_id=target_user_id, role_id=role.role_id, granted_by_user_id=actor_user_id)
    db.add(assignment)
    db.flush()
    _audit(db, "ROLE_GRANT", user_id=target_user_id, details={"role": role_code, "actor_user_id": str(actor_user_id)})
    db.commit()
    return assignment.assignment_id


def revoke_application_role(db: Session, *, actor_user_id: UUID, target_user_id: UUID, role_code: str) -> None:
    actor = db.get(AppUser, actor_user_id)
    _, permissions = active_roles_and_permissions(db, actor_user_id)
    if actor is None or not actor.is_active or "role:assign" not in permissions:
        raise HumanAuthError("INSUFFICIENT_PERMISSION", "Role assignment permission is required.", 403)
    assignment = db.scalar(
        select(AppUserRole).join(AppRole, AppRole.role_id == AppUserRole.role_id)
        .where(AppUserRole.user_id == target_user_id, AppRole.code == role_code, AppUserRole.revoked_at.is_(None))
        .with_for_update()
    )
    if assignment is None:
        raise ValueError("The user does not have this active role.")
    assignment.revoked_at = datetime.now(timezone.utc)
    assignment.revoked_by_user_id = actor_user_id
    _audit(db, "ROLE_REVOCATION", user_id=target_user_id, details={"role": role_code, "actor_user_id": str(actor_user_id)})
    db.commit()


def _new_refresh_token(db: Session, user: AppUser, family_id: UUID, request: Request | None, *, expires_at: datetime | None = None) -> tuple[AppUserSession, str, str]:
    settings = auth_settings()
    now = datetime.now(timezone.utc)
    raw_refresh = secrets.token_urlsafe(48)
    raw_csrf = secrets.token_urlsafe(32)
    session = AppUserSession(
        session_id=uuid4(), token_family_id=family_id, user_id=user.user_id,
        refresh_token_hash=_refresh_hash(raw_refresh), csrf_token_hash=_csrf_hash(raw_csrf),
        created_at=now, expires_at=expires_at or now + timedelta(days=settings.refresh_ttl_days),
        user_agent=(request.headers.get("user-agent", "")[:512] or None) if request else None,
        ip_address=request.client.host if request and request.client else None,
    )
    db.add(session)
    db.flush()
    return session, raw_refresh, raw_csrf


def _user_response(db: Session, user: AppUser, family_id: UUID) -> AuthPrincipal:
    if not user.is_active:
        raise HumanAuthError("UNAUTHORIZED", "Email or password is incorrect.")
    return principal_for_user(db, user, family_id)


def login(db: Session, email: str, password: str, request: Request) -> tuple[AuthPrincipal, str, str, str, int]:
    auth_settings()  # Fail before creating session records when signing configuration is absent.
    normalized = normalize_email(email)
    user = db.scalar(select(AppUser).where(AppUser.email_normalized == normalized).with_for_update())
    # Perform an Argon2 verification even for unknown identities to reduce account enumeration by timing.
    valid_password = verify_password(user.password_hash, password) if user and user.password_hash else verify_password(_DUMMY_PASSWORD_HASH, password)
    if user is None or not valid_password or not user.is_active:
        _audit(db, "LOGIN_FAILURE", user_id=user.user_id if user else None, request=request, details={"identifier_hash": hashlib.sha256(normalized.encode()).hexdigest()})
        db.commit()
        raise HumanAuthError("UNAUTHORIZED", "Email or password is incorrect.")
    now = datetime.now(timezone.utc)
    user.last_login_at = now
    family_id = uuid4()
    session, refresh_token, csrf_token = _new_refresh_token(db, user, family_id, request)
    _audit(db, "LOGIN_SUCCESS", user_id=user.user_id, session_id=session.session_id, request=request)
    db.commit()
    return principal_for_user(db, user, family_id), refresh_token, csrf_token, *create_access_token(user.user_id, family_id),


def rotate_refresh_token(db: Session, raw_token: str, request: Request) -> tuple[AuthPrincipal, str, str, str, int]:
    auth_settings()  # Fail before rotating a stored token if signing configuration is invalid.
    now = datetime.now(timezone.utc)
    old = db.scalar(select(AppUserSession).where(AppUserSession.refresh_token_hash == _refresh_hash(raw_token)).with_for_update())
    if old is None:
        db.rollback()
        raise HumanAuthError("UNAUTHORIZED", "A valid refresh session is required.")
    if old.revoked_at is not None:
        db.execute(update(AppUserSession).where(AppUserSession.token_family_id == old.token_family_id, AppUserSession.revoked_at.is_(None)).values(revoked_at=now))
        _audit(db, "REFRESH_REUSE_DETECTED", user_id=old.user_id, session_id=old.session_id, request=request)
        db.commit()
        raise HumanAuthError("UNAUTHORIZED", "The refresh session is no longer valid.")
    user = db.get(AppUser, old.user_id)
    if old.expires_at <= now or user is None or not user.is_active:
        old.revoked_at = now
        _audit(db, "SESSION_REVOKED", user_id=old.user_id, session_id=old.session_id, request=request, details={"reason": "EXPIRED_OR_INACTIVE"})
        db.commit()
        raise HumanAuthError("UNAUTHORIZED", "A valid refresh session is required.")
    new_session, new_refresh, csrf_token = _new_refresh_token(db, user, old.token_family_id, request, expires_at=now + timedelta(days=auth_settings().refresh_ttl_days))
    old.revoked_at = now
    old.replaced_by_session_id = new_session.session_id
    _audit(db, "REFRESH", user_id=user.user_id, session_id=new_session.session_id, request=request)
    db.commit()
    principal = principal_for_user(db, user, old.token_family_id)
    access, ttl = create_access_token(user.user_id, old.token_family_id)
    return principal, new_refresh, csrf_token, access, ttl


def logout(db: Session, raw_token: str | None, request: Request) -> None:
    if not raw_token:
        return
    row = db.scalar(select(AppUserSession).where(AppUserSession.refresh_token_hash == _refresh_hash(raw_token)).with_for_update())
    if row is None:
        return
    now = datetime.now(timezone.utc)
    db.execute(update(AppUserSession).where(AppUserSession.token_family_id == row.token_family_id, AppUserSession.revoked_at.is_(None)).values(revoked_at=now))
    _audit(db, "LOGOUT", user_id=row.user_id, session_id=row.session_id, request=request)
    db.commit()


def bootstrap_first_admin(db: Session, email: str, display_name: str, password: str) -> UUID:
    """Create exactly one initial administrator; callers must explicitly invoke this operation."""
    normalized = normalize_email(email)
    display_name = display_name.strip()
    if not display_name or len(display_name) > 200:
        raise ValueError("Display name must contain 1 to 200 characters.")
    password_hash = hash_password(password)
    try:
        db.execute(text("SELECT pg_advisory_xact_lock(734201, 1)"))
        admin_role = db.scalar(select(AppRole).where(AppRole.code == "ADMIN"))
        if admin_role is None:
            raise RuntimeError("Application roles are not installed; apply the reviewed auth migration first.")
        existing = db.scalar(select(AppUser.user_id).join(AppUserRole, AppUserRole.user_id == AppUser.user_id).where(AppUserRole.role_id == admin_role.role_id, AppUserRole.revoked_at.is_(None)).limit(1))
        if existing is not None:
            raise RuntimeError("An administrator already exists; bootstrap is one-time only.")
        if db.scalar(select(AppUser.user_id).where(AppUser.email_normalized == normalized)) is not None:
            raise RuntimeError("The requested email already belongs to an application user.")
        user = AppUser(email=normalized, full_name=display_name.strip(), email_normalized=normalized, password_hash=password_hash, display_name=display_name.strip(), is_active=True)
        db.add(user)
        db.flush()
        db.add(AppUserRole(user_id=user.user_id, role_id=admin_role.role_id, granted_at=datetime.now(timezone.utc)))
        _audit(db, "INITIAL_ADMIN_BOOTSTRAP", user_id=user.user_id, details={"role": "ADMIN"})
        db.commit()
        return user.user_id
    except Exception:
        db.rollback()
        raise


def _require_access_credentials(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> HTTPAuthorizationCredentials | None:
    """Reject missing credentials before FastAPI resolves a database session."""
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else request.cookies.get("preidr_access")
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "A valid access token is required."}, headers={"WWW-Authenticate": "Bearer"})
    return credentials


def get_current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_require_access_credentials),
    db: Session = Depends(get_db),
) -> AuthPrincipal:
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else request.cookies.get("preidr_access")
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "A valid access token is required."}, headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = decode_access_token(token)
        family_id = UUID(claims["sid"])
        user = db.get(AppUser, UUID(claims["sub"]))
        active_session = db.scalar(select(AppUserSession).where(AppUserSession.token_family_id == family_id, AppUserSession.revoked_at.is_(None), AppUserSession.expires_at > datetime.now(timezone.utc)).limit(1))
        if user is None or not user.is_active or active_session is None:
            raise HumanAuthError("UNAUTHORIZED", "A valid access token is required.")
        if credentials is None and request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            if not verify_csrf(request.cookies.get("preidr_csrf"), request.headers.get("X-CSRF-Token"), active_session.csrf_token_hash):
                raise HTTPException(status_code=403, detail={"code": "CSRF_VALIDATION_FAILED", "message": "A valid CSRF token is required."})
        return principal_for_user(db, user, family_id)
    except HumanAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}, headers={"WWW-Authenticate": "Bearer"}) from exc


def require_permission(permission: str):
    def dependency(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
        if permission not in principal.permissions:
            raise HTTPException(status_code=403, detail={"code": "INSUFFICIENT_PERMISSION", "message": "Required application permission is not assigned."})
        return principal
    return dependency


def require_role(role: str):
    def dependency(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
        if role not in principal.roles:
            raise HTTPException(status_code=403, detail={"code": "INSUFFICIENT_ROLE", "message": "Required application role is not assigned."})
        return principal
    return dependency


_DUMMY_PASSWORD_HASH = PASSWORD_HASHER.hash(secrets.token_urlsafe(48))
