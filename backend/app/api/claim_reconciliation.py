from typing import Any
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)

from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)
from backend.app.modules.payer_preidr.services.claim_reconciliation_service import (
    normalize_amount,
)


_FINANCIAL_COMPARISON_FIELDS = (
    "billed_amount",
    "allowed_amount",
    "paid_amount",
)


router = APIRouter(
    prefix="/api/payer-preidr/reconciliation",
    tags=["PY-03 Claim Reconciliation"],
)
logger = logging.getLogger(__name__)


@router.post("/run")
async def run_claim_reconciliation(
    request: Request,
    payload: dict[str, Any],
    _actor: AuthenticatedActor = Depends(
        require_permission(Permission.CLAIM_RECONCILIATION)
    ),
):
    payload = parse_json_with_decimals(await request.body())
    dispute = payload.get("dispute")
    document_result = payload.get("document_result")

    if not isinstance(dispute, dict):
        raise HTTPException(
            status_code=400,
            detail="A valid dispute dictionary is required.",
        )

    if not isinstance(document_result, dict):
        raise HTTPException(
            status_code=400,
            detail="A valid document result dictionary is required.",
        )

    try:
        result = claim_reconciliation_agent.run(
            dispute=dispute,
            document_result=document_result,
        )
        comparisons = result.get("comparisons", {})
        for field in _FINANCIAL_COMPARISON_FIELDS:
            comparison = comparisons.get(field)
            if isinstance(comparison, dict):
                for value_key in ("dispute_value", "document_value"):
                    amount = normalize_amount(comparison.get(value_key))
                    if amount is not None:
                        comparison[value_key] = amount

        return JSONResponse(content=decimal_safe_json_value({
            "success": True,
            "message": "Claim reconciliation completed.",
            "data": result,
        }))

    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="Claim reconciliation input could not be processed.",
        ) from None
    except Exception as exc:
        logger.error("Claim reconciliation failed error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Claim reconciliation could not be completed.",
        ) from None