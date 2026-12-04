"""PY-15 Negotiation Strategy API endpoint."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import (
    NegotiationAssessmentRequest,
    PY15Config,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/negotiation-strategy",
    tags=["PY-15 Negotiation Strategy"],
)
logger = logging.getLogger(__name__)


@router.post("/run")
async def run_negotiation_strategy(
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
        req = NegotiationAssessmentRequest.model_validate(parsed)
        cfg = PY15Config.model_validate(config_raw) if config_raw is not None else None
        result = run_py15(req, cfg)
        return JSONResponse(
            content=decimal_safe_json_value(
                {
                    "success": True,
                    "message": "Negotiation strategy assessment completed.",
                    "data": result.model_dump(mode="json"),
                }
            )
        )
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Negotiation strategy input could not be processed.") from None
    except Exception as exc:
        logger.error("PY-15 negotiation strategy failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Negotiation strategy assessment could not be completed.") from None
