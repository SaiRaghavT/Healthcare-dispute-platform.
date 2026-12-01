"""OIDC token verification and database-backed tenant RBAC."""

import logging
import os
from dataclasses import dataclass
from enum import Enum
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from psycopg2 import Error as PsycopgError

from backend.app.core.database import get_db_connection


logger = logging.getLogger(__name__)
MAX_TOKEN_LIFETIME_SECONDS = 3600


class Role(str, Enum):
    PAYER_ADMINISTRATOR = "PAYER_ADMINISTRATOR"
    DISPUTE_ANALYST = "DISPUTE_ANALYST"
    REVIEWER = "REVIEWER"
    READ_ONLY_AUDITOR = "READ_ONLY_AUDITOR"


class Permission(str, Enum):
    CLAIM_READ = "claim:read"
    CLAIM_SUBMIT = "claim:submit"
    CLAIM_ADJUDICATE = "claim:adjudicate"
    CLAIM_PAYMENT_SIMULATE = "claim:payment_simulate"
    CLAIM_DISPUTE_INITIATE = "claim:dispute_initiate"
    DISPUTE_INTAKE = "dispute:intake"
    DOCUMENT_ANALYZE = "document:analyze"
    CLAIM_RECONCILIATION = "claim:reconcile"
    DISPUTE_VALIDATION = "dispute:validate"
    WORKFLOW_EXECUTE = "workflow:execute"
    WORKFLOW_READ = "workflow:read"
    WORKFLOW_REVIEW = "workflow:review"
    TENANT_ADMIN = "tenant:admin"
    APP_PREIDR = "app:preidr"
    APP_CRM = "app:crm"


ROLE_PERMISSIONS = {
    Role.PAYER_ADMINISTRATOR: frozenset(Permission),
    Role.DISPUTE_ANALYST: frozenset(
        {
            Permission.CLAIM_READ,
            Permission.CLAIM_SUBMIT,
            Permission.CLAIM_ADJUDICATE,
            Permission.CLAIM_PAYMENT_SIMULATE,
            Permission.CLAIM_DISPUTE_INITIATE,
            Permission.DISPUTE_INTAKE,
            Permission.DOCUMENT_ANALYZE,
            Permission.CLAIM_RECONCILIATION,
            Permission.DISPUTE_VALIDATION,
            Permission.WORKFLOW_EXECUTE,
            Permission.WORKFLOW_READ,
            Permission.APP_PREIDR,
        }
    ),
    Role.REVIEWER: frozenset(
        {
            Permission.CLAIM_READ,
            Permission.DOCUMENT_ANALYZE,
            Permission.CLAIM_RECONCILIATION,
            Permission.DISPUTE_VALIDATION,
            Permission.WORKFLOW_READ,
            Permission.WORKFLOW_REVIEW,
            Permission.APP_CRM,
        }
    ),
    Role.READ_ONLY_AUDITOR: frozenset({Permission.WORKFLOW_READ, Permission.CLAIM_READ, Permission.APP_CRM}),
}


@dataclass(frozen=True)
class AuthenticatedActor:
    issuer: str
    subject: str
    organization_id: UUID
    role: Role


_jwks_clients: dict[str, PyJWKClient] = {}
_bearer_scheme = HTTPBearer(auto_error=False)


def _oidc_configuration() -> tuple[str, str, str]:
    issuer = os.getenv("OIDC_ISSUER", "")
    audience = os.getenv("OIDC_AUDIENCE", "")
    jwks_url = os.getenv("OIDC_JWKS_URL", "")
    if not issuer or not audience or not jwks_url:
        logger.error("OIDC authentication is not configured.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured.",
        )
    if os.getenv("APP_ENV", "").casefold() == "production" and (
        not issuer.startswith("https://") or not jwks_url.startswith("https://")
    ):
        logger.error("OIDC authentication requires HTTPS configuration.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured securely.",
        )
    return issuer, audience, jwks_url


def oidc_configuration_is_ready() -> bool:
    try:
        _oidc_configuration()
    except HTTPException:
        return False
    return True


def _decode_bearer_token(token: str, issuer: str, audience: str, jwks_url: str):
    try:
        client = _jwks_clients.get(jwks_url)
        if client is None:
            client = PyJWKClient(jwks_url, cache_keys=True, lifespan=300)
            _jwks_clients[jwks_url] = client
        signing_key = client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            leeway=30,
        )
    except jwt.PyJWKClientConnectionError:
        logger.error("OIDC signing keys are unavailable.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication provider is temporarily unavailable.",
        ) from None
    except jwt.PyJWTError as exc:
        logger.warning("OIDC bearer token validation failed error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if claims["exp"] - claims["iat"] > MAX_TOKEN_LIFETIME_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token lifetime exceeds the allowed limit.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return claims


def get_current_actor(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AuthenticatedActor:
    if credentials is None or not credentials.credentials.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer authentication is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    issuer, audience, jwks_url = _oidc_configuration()
    claims = _decode_bearer_token(
        credentials.credentials.strip(),
        issuer,
        audience,
        jwks_url,
    )
    if claims.get("iss") != issuer:
        raise HTTPException(status_code=401, detail="Invalid bearer token.")

    requested_organization = request.headers.get("X-Organization-ID")
    try:
        organization_id = UUID(requested_organization) if requested_organization else None
    except ValueError:
        raise HTTPException(status_code=400, detail="X-Organization-ID is invalid.") from None

    connection = None
    try:
        connection = get_db_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT m.organization_id, m.role
                FROM organization_memberships AS m
                JOIN organizations AS o ON o.id = m.organization_id
                WHERE m.issuer = %s AND m.subject = %s
                  AND m.active = TRUE AND o.active = TRUE
                  AND (%s::uuid IS NULL OR m.organization_id = %s::uuid)
                ORDER BY m.organization_id
                """,
                (issuer, claims["sub"], organization_id, organization_id),
            )
            memberships = cursor.fetchall()
    except (PsycopgError, RuntimeError):
        logger.error("Identity membership lookup failed.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authorization is temporarily unavailable.",
        ) from None
    finally:
        if connection is not None:
            connection.close()

    if not memberships:
        raise HTTPException(status_code=403, detail="No active organization membership.")
    if organization_id is None and len(memberships) != 1:
        raise HTTPException(
            status_code=400,
            detail="X-Organization-ID is required for users with multiple organizations.",
        )
    row_organization, role_value = memberships[0]
    try:
        role = Role(role_value)
    except ValueError:
        logger.error("Authorization membership contains an unsupported role.")
        raise HTTPException(status_code=403, detail="Organization membership is invalid.") from None
    return AuthenticatedActor(
        issuer=issuer,
        subject=claims["sub"],
        organization_id=row_organization,
        role=role,
    )


def require_permission(permission: Permission):
    def authorize(actor: AuthenticatedActor = Depends(get_current_actor)):
        if permission not in ROLE_PERMISSIONS[actor.role]:
            raise HTTPException(status_code=403, detail="Insufficient permissions.")
        return actor

    return authorize


def require_all_permissions(*permissions: Permission):
    def authorize(actor: AuthenticatedActor = Depends(get_current_actor)):
        granted = ROLE_PERMISSIONS[actor.role]
        if any(permission not in granted for permission in permissions):
            raise HTTPException(status_code=403, detail="Insufficient permissions.")
        return actor

    return authorize
