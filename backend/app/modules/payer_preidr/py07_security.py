"""Mandatory identity and database-managed, dispute-scoped PY-07 capabilities."""
from datetime import datetime, timezone
import math

from fastapi import Depends, HTTPException
from jose import JWTError, jwt
from sqlalchemy import select
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from .config import settings
from .security import oauth2_scheme
from .py07_persistence_models import PY07AccessGrant
from .py07_locking import lock_dispute


ROLE_PERMISSIONS = {
    "GRANT_ADMIN": frozenset({"grant.provision", "grant.revoke", "grant.list"}),
    "ASSESSOR": frozenset({"assessment.execute", "assessment.read", "review.create", "review.read"}),
    "REVIEWER": frozenset({"assessment.read", "review.create", "review.read", "review.start", "review.observe",
                           "review.request_information", "review.complete"}),
    "SUPERVISOR": frozenset({"assessment.read", "review.create", "review.read", "review.start", "review.observe",
                             "review.request_information", "review.complete", "review.cancel"}),
}


def api_error(status, code, message):
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def utc(value):
    # SQLite loses tzinfo; all PY-07 persisted timestamps are UTC by contract.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def require_py07_subject(token: str | None = Depends(oauth2_scheme)) -> str:
    if token is None:
        raise HTTPException(401, detail={"code": "authentication_required", "message": "Authentication is required."},
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        issuer, audience = settings.py07_jwt_issuer, settings.py07_jwt_audience
        algorithms = settings.py07_jwt_algorithms
        key = settings.py07_jwt_verification_key.get_secret_value() if settings.py07_jwt_verification_key else ""
        parsed = urlsplit(issuer or "")
        if (not issuer or issuer != issuer.strip() or parsed.scheme != "https" or not parsed.netloc
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not audience or audience != audience.strip() or len(audience)>180
                or len(algorithms) != 1 or algorithms[0] not in {"RS256", "HS256"}):
            raise ValueError()
        if algorithms[0] == "RS256":
            public = load_pem_public_key(key.encode())
            if not isinstance(public, RSAPublicKey) or public.key_size < 2048:
                raise ValueError()
        elif len(key.encode()) < 32 or "BEGIN " in key or key.startswith("ssh-"):
            raise ValueError()
    except (ValueError, TypeError):
        raise api_error(503, "authentication_unavailable", "Trusted authentication is not configured.")
    try:
        header = jwt.get_unverified_header(token)
        if (header.get("alg") not in algorithms or any(k in header for k in ("jku", "jwk", "x5u", "crit"))
                or settings.py07_jwt_key_id is not None and header.get("kid") != settings.py07_jwt_key_id):
            raise ValueError()
        claims = jwt.decode(token, key, algorithms=list(algorithms), issuer=issuer, audience=audience,
                            options={"require_exp": True, "require_sub": True, "require_iss": True,
                                     "require_aud": True, "require_iat": True})
        subject = claims.get("sub")
        if (not isinstance(subject, str) or not subject.strip() or subject != subject.strip() or len(subject) > 180
                or any(type(claims.get(k)) not in (int,float) or not math.isfinite(claims[k]) for k in ("exp","iat"))
                or claims["exp"] <= claims["iat"] or claims["iat"] > datetime.now(timezone.utc).timestamp()
                or "nbf" in claims and (type(claims["nbf"]) not in (int,float) or not math.isfinite(claims["nbf"]))):
            raise ValueError("invalid identity")
        return subject
    except (JWTError, ValueError, TypeError, OverflowError):
        raise HTTPException(401, detail={"code": "invalid_token", "message": "Authentication token is invalid or expired."},
                            headers={"WWW-Authenticate": "Bearer"}) from None


def require_permissions(session, subject, dispute_id, permissions, *, now, write=False, conceal=False):
    if write:
        lock_dispute(session, dispute_id)
    query = select(PY07AccessGrant).where(PY07AccessGrant.subject_reference == subject,
                                        PY07AccessGrant.dispute_id == dispute_id)
    query = query.execution_options(populate_existing=True)
    grants = session.scalars(query).all()
    allowed = {g.permission: g for g in grants if g.active and utc(g.valid_until) > now
               and g.permission in ROLE_PERMISSIONS.get(g.role, frozenset()) and g.policy_reference.strip()}
    if not set(permissions).issubset(allowed):
        if conceal:
            raise api_error(404, "not_found", "Requested resource was not found.")
        raise api_error(403, "permission_denied", "Permission is not granted for this dispute and operation.")
    return tuple(allowed[p] for p in sorted(permissions))
