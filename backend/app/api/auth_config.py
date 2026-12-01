"""Public OIDC client metadata and development-only automatic demo login endpoint."""

import hmac
import json
import os
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.core.authorization import _oidc_configuration
from scripts.dev_oidc_server import ROLE_SUBJECTS, mint_token


router = APIRouter(prefix="/api/auth", tags=["Authentication"])

_DEV_AUTO_LOGIN_ENVS = frozenset({"local", "development"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_loopback_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme == "http" and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


class DevLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=256)


def _dev_login_credentials_configured() -> bool:
    if os.getenv("DEV_LOGIN_USERNAME", "").strip() and os.getenv("DEV_LOGIN_PASSWORD", ""):
        return True
    raw_users = os.getenv("DEV_LOGIN_USERS_JSON", "").strip()
    if not raw_users:
        return False
    try:
        parsed = json.loads(raw_users)
        return isinstance(parsed, dict) and len(parsed) > 0
    except json.JSONDecodeError:
        return False


def _resolve_dev_login_role(username: str, password: str) -> str | None:
    expected_user = os.getenv("DEV_LOGIN_USERNAME", "").strip()
    expected_pass = os.getenv("DEV_LOGIN_PASSWORD", "")
    default_role = os.getenv("DEV_LOGIN_ROLE", "admin").strip().lower() or "admin"
    if (
        expected_user
        and expected_pass
        and default_role in ROLE_SUBJECTS
        and hmac.compare_digest(username.strip().encode("utf-8"), expected_user.encode("utf-8"))
        and hmac.compare_digest(password.encode("utf-8"), expected_pass.encode("utf-8"))
    ):
        return default_role

    raw_users = os.getenv("DEV_LOGIN_USERS_JSON", "").strip()
    if raw_users:
        try:
            users_map = json.loads(raw_users)
        except json.JSONDecodeError:
            users_map = {}
        if isinstance(users_map, dict):
            entry = users_map.get(username.strip())
            if isinstance(entry, dict):
                entry_pass = str(entry.get("password") or "")
                entry_role = str(entry.get("role") or "admin").strip().lower()
                if (
                    entry_pass
                    and entry_role in ROLE_SUBJECTS
                    and hmac.compare_digest(password.encode("utf-8"), entry_pass.encode("utf-8"))
                ):
                    return entry_role
    return None


@router.get("/config")
def oidc_client_configuration() -> dict[str, str]:
    """Expose only the public issuer and audience needed by an OIDC SPA client."""
    try:
        issuer, audience, _jwks_url = _oidc_configuration()
    except HTTPException:
        return {"status": "unavailable"}
    client_id = os.getenv("OIDC_CLIENT_ID", "").strip()
    if not client_id:
        return {"status": "unavailable"}
    return {
        "status": "ready",
        "authority": issuer,
        "client_id": client_id,
    }


@router.post("/dev-login")
def dev_credential_login(payload: DevLoginRequest) -> dict[str, Any]:
    """Development-only credential login issuing a standard signed local-OIDC JWT.

    Disabled outside local/development and non-loopback OIDC setups. Credentials must be
    configured via environment variables and are never hardcoded.
    """
    app_env = os.getenv("APP_ENV", "").strip().lower()
    if app_env not in _DEV_AUTO_LOGIN_ENVS:
        raise HTTPException(
            status_code=403,
            detail="Development credential login is disabled outside local/development environments.",
        )

    issuer, audience, jwks_url = _oidc_configuration()
    if not _is_loopback_url(issuer) or not _is_loopback_url(jwks_url):
        raise HTTPException(
            status_code=403,
            detail="Development credential login requires loopback local OIDC endpoints.",
        )

    role = _resolve_dev_login_role(payload.username, payload.password)
    if role is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password. Please try again.",
        )

    token = mint_token(
        subject=ROLE_SUBJECTS[role],
        issuer=issuer,
        audience=audience,
        lifetime_seconds=1800,
    )
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": 1800,
        "role": role,
    }


@router.post("/dev-demo-session")
def create_dev_demo_session() -> dict[str, Any]:
    """Issue a short-lived local OIDC admin bearer token ONLY in local/development loopback setups.

    This endpoint never bypasses authentication or authorization: the minted token is a standard
    RS256 local-OIDC JWT verified downstream via JWKS signature checks, PostgreSQL active
    organization membership lookup, RBAC, and tenant isolation.
    """
    app_env = os.getenv("APP_ENV", "").strip().lower()
    if app_env not in _DEV_AUTO_LOGIN_ENVS:
        raise HTTPException(
            status_code=403,
            detail="Automatic development demo login is disabled outside local/development environments.",
        )

    issuer, audience, jwks_url = _oidc_configuration()
    if not _is_loopback_url(issuer) or not _is_loopback_url(jwks_url):
        raise HTTPException(
            status_code=403,
            detail="Automatic development demo login requires loopback local OIDC endpoints.",
        )

    token = mint_token(
        subject=ROLE_SUBJECTS["admin"],
        issuer=issuer,
        audience=audience,
        lifetime_seconds=1800,
    )
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": 1800,
        "role": "admin",
    }
