"""PY-11 Batching Intelligence API endpoint."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.agents.py11_batching import run_py11
from backend.app.modules.payer_preidr.agents.py11_batching.schemas import (
    BatchAssessmentRequest,
    BatchingConfig,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/batching",
    tags=["PY-11 Batching Intelligence"],
)
logger = logging.getLogger(__name__)


@router.post("/run")
async def run_batching_intelligence(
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
        req = BatchAssessmentRequest.model_validate(parsed)
        cfg = BatchingConfig.model_validate(config_raw) if config_raw is not None else None
        result = run_py11(req, cfg)
        return JSONResponse(
            content=decimal_safe_json_value(
                {
                    "success": True,
                    "message": "Batching assessment completed.",
                    "data": result.model_dump(mode="json"),
                }
            )
        )
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Batching input could not be processed.") from None
    except Exception as exc:
        logger.error("PY-11 batching failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Batching assessment could not be completed.") from None
