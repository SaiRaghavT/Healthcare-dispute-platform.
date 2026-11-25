"""Public, non-secret OIDC client metadata for the browser application."""

import os

from fastapi import APIRouter, HTTPException

from backend.app.core.authorization import _oidc_configuration


router = APIRouter(prefix="/api/auth", tags=["Authentication"])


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
