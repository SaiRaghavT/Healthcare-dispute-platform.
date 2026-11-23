"""Tenant-scoped read APIs for the payer CRM workspace."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg2 import Error as PsycopgError

from backend.app.core.authorization import AuthenticatedActor, Permission, require_permission
from backend.app.core.llm.llm_config import (
    LLMConfigurationError,
    get_llm_config,
    validate_llm_config,
)
from backend.app.modules.payer_preidr.repositories import dispute_repository


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/payer-crm", tags=["Payer CRM"])


@router.get("/disputes")
def list_crm_disputes(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """List existing tenant disputes and their persisted workflow summaries."""
    try:
        disputes = dispute_repository.list_crm_disputes(
            str(actor.organization_id), limit=limit, offset=offset
        )
    except (PsycopgError, RuntimeError, ValueError) as error:
        logger.warning("CRM dispute list unavailable error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="CRM disputes are temporarily unavailable.") from None
    return {
        "disputes": disputes,
        "limit": limit,
        "offset": offset,
        "has_more": len(disputes) == limit,
    }


@router.get("/llm-status")
def crm_llm_status(
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """Expose safe backend LLM configuration status without returning credentials."""
    del actor
    config = get_llm_config()
    if not config.enabled:
        return {
            "status": "disabled",
            "enabled": False,
            "provider": config.provider,
            "model": config.model,
            "key_configured": bool(config.api_key),
        }
    try:
        validate_llm_config(config)
    except LLMConfigurationError:
        return {
            "status": "invalid",
            "enabled": True,
            "provider": config.provider,
            "model": config.model,
            "key_configured": bool(config.api_key),
            "message": "Backend LLM configuration is incomplete or invalid.",
        }
    return {
        "status": "configured",
        "enabled": True,
        "provider": config.provider,
        "model": config.model,
        "key_configured": bool(config.api_key),
    }
