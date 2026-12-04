from typing import Any
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)

from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/validation",
    tags=["PY-04 Data Validation"],
)
logger = logging.getLogger(__name__)


@router.post("/validate")
@router.post("/run")
async def run_data_validation(
    request: Request,
    payload: dict[str, Any],
    _actor: AuthenticatedActor = Depends(
        require_permission(Permission.DISPUTE_VALIDATION)
    ),
):
    """
    Validate a complete or partial dispute package.

    Payload attributes:
    - dispute: Mapping of dispute intake submission fields (Required).
    - document_result: Optional document intelligence analysis from PY-02.
    - reconciliation_result: Optional reconciliation output from PY-03.

    Checks:
    - Completeness
    - Formats & Data Types
    - Chronological & Entity Consistency
    - Financial Integrity & Discrepancy Conflicts
    """
    payload = parse_json_with_decimals(await request.body())
    dispute = payload.get("dispute")
    document_result = payload.get("document_result")
    reconciliation_result = payload.get("reconciliation_result")

    if not isinstance(dispute, dict):
        raise HTTPException(
            status_code=400,
            detail="A valid dispute dictionary is required.",
        )

    if document_result is not None and not isinstance(document_result, dict):
        raise HTTPException(
            status_code=400,
            detail="document_result must be a dictionary when provided.",
        )

    if reconciliation_result is not None and not isinstance(reconciliation_result, dict):
        raise HTTPException(
            status_code=400,
            detail="reconciliation_result must be a dictionary when provided.",
        )

    try:
        result = data_validation_agent.validate(
            dispute=dispute,
            document_result=document_result,
            reconciliation_result=reconciliation_result,
        )

        return JSONResponse(content=decimal_safe_json_value({
            "success": True,
            "message": "Dispute package validation completed.",
            "data": result,
        }))

    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="Dispute package could not be validated.",
        ) from None
    except Exception as exc:
        logger.error("Dispute validation failed error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Dispute package validation could not be completed.",
        ) from None
