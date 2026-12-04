"""Public OIDC client metadata and development-only automatic demo login endpoint."""

import hmac
import json
import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.core.authorization import _oidc_configuration
from scripts.dev_oidc_server import ROLE_SUBJECTS, mint_token

ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_DEV_CREDENTIALS_FILE = ROOT_DIR / "dev_credentials.json"
_PASSWORD_HASHER = PasswordHasher()


router = APIRouter(prefix="/api/auth", tags=["Authentication"])

_DEV_AUTO_LOGIN_ENVS = frozenset({"local", "development"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_loopback_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme == "http" and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


class DevLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=256)
    app: Literal["preidr", "crm"] | None = None


def _load_dev_credentials_file() -> dict[str, Any]:
    raw_path = os.getenv("DEV_CREDENTIALS_FILE", "").strip()
    path = Path(raw_path) if raw_path else DEFAULT_DEV_CREDENTIALS_FILE
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _verify_argon2_hash(password_hash: str, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _resolve_dev_login_account(
    username: str,
    password: str,
    requested_app: str | None,
) -> dict[str, str] | None:
    clean_user = username.strip()

    # 1. File-backed Argon2id credential store (separate Pre-IDR & CRM accounts)
    file_users = _load_dev_credentials_file()
    file_entry = file_users.get(clean_user)
    if isinstance(file_entry, dict):
        if _verify_argon2_hash(str(file_entry.get("password_hash") or ""), password):
            account_app = str(file_entry.get("app") or "").strip().lower()
            if account_app and requested_app != account_app:
                raise HTTPException(
                    status_code=403,
                    detail="Access denied (403): this account is not authorized for this application.",
                )
            subject = str(file_entry.get("subject") or "").strip()
            role = str(file_entry.get("role") or "").strip()
            if subject and role:
                return {"subject": subject, "role": role, "app": account_app}
        return None

    # 2. Environment-configured single user (for automated tests)
    expected_user = os.getenv("DEV_LOGIN_USERNAME", "").strip()
    expected_pass = os.getenv("DEV_LOGIN_PASSWORD", "")
    default_role = os.getenv("DEV_LOGIN_ROLE", "admin").strip().lower() or "admin"
    if (
        expected_user
        and expected_pass
        and default_role in ROLE_SUBJECTS
        and hmac.compare_digest(clean_user.encode("utf-8"), expected_user.encode("utf-8"))
        and hmac.compare_digest(password.encode("utf-8"), expected_pass.encode("utf-8"))
    ):
        return {"subject": ROLE_SUBJECTS[default_role], "role": default_role, "app": requested_app or ""}

    # 3. Environment-configured JSON user map (Argon2id hash or plaintext for test harnesses)
    raw_users = os.getenv("DEV_LOGIN_USERS_JSON", "").strip()
    if raw_users:
        try:
            users_map = json.loads(raw_users)
        except json.JSONDecodeError:
            users_map = {}
        if isinstance(users_map, dict):
            entry = users_map.get(clean_user)
            if isinstance(entry, dict):
                entry_hash = str(entry.get("password_hash") or "")
                entry_pass = str(entry.get("password") or "")
                entry_role = str(entry.get("role") or "admin").strip().lower()
                entry_app = str(entry.get("app") or "").strip().lower()
                valid = (
                    _verify_argon2_hash(entry_hash, password)
                    if entry_hash
                    else (bool(entry_pass) and hmac.compare_digest(password.encode("utf-8"), entry_pass.encode("utf-8")))
                )
                if valid:
                    if entry_app and requested_app != entry_app:
                        raise HTTPException(
                            status_code=403,
                            detail="Access denied (403): this account is not authorized for this application.",
                        )
                    subject = str(entry.get("subject") or ROLE_SUBJECTS.get(entry_role, "")).strip()
                    if subject:
                        return {"subject": subject, "role": entry_role, "app": entry_app}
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

    account = _resolve_dev_login_account(payload.username, payload.password, payload.app)
    if account is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid username or password. Please try again.",
        )

    token = mint_token(
        subject=account["subject"],
        issuer=issuer,
        audience=audience,
        lifetime_seconds=1800,
    )
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": 1800,
        "role": account["role"],
        "app": account["app"],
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
