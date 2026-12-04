"""PY-16 IDR Readiness API endpoint."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from backend.app.modules.payer_preidr.agents.py16_idr_readiness.schemas import (
    PY16Config,
    PY16Request,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/idr-readiness",
    tags=["PY-16 IDR Readiness"],
)
logger = logging.getLogger(__name__)


@router.post("/run")
async def run_idr_readiness(
    request: Request,
    payload: dict[str, Any],
    _actor: AuthenticatedActor = Depends(
        require_permission(Permission.DISPUTE_VALIDATION)
    ),
):
    del payload
    parsed = parse_json_with_decimals(await request.body())
    config_raw = parsed.pop("config", None) if isinstance(parsed, dict) else None
    try:
        req = PY16Request.model_validate(parsed)
        cfg = PY16Config.model_validate(config_raw) if config_raw is not None else None
        result = run_py16(req, cfg)
        return JSONResponse(
            content=decimal_safe_json_value(
                {
                    "success": True,
                    "message": "IDR readiness assessment completed.",
                    "data": result.model_dump(mode="json"),
                }
            )
        )
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="IDR readiness input could not be processed.") from None
    except Exception as exc:
        logger.error("PY-16 IDR readiness failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="IDR readiness assessment could not be completed.") from None
