"""PY-05 QPA Validation API endpoint."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.agents.qpa_validation_agent import (
    qpa_validation_agent,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/qpa-validation",
    tags=["PY-05 QPA Validation"],
)
logger = logging.getLogger(__name__)


@router.post("/run")
async def run_qpa_validation(
    request: Request,
    payload: dict[str, Any],
    _actor: AuthenticatedActor = Depends(
        require_permission(Permission.DISPUTE_VALIDATION)
    ),
):
    """Run PY-05 QPA validation on a dispute package and optional QPA inputs."""
    del payload
    parsed = parse_json_with_decimals(await request.body())
    dispute = parsed.get("dispute")
    if not isinstance(dispute, dict):
        raise HTTPException(
            status_code=400,
            detail="A valid dispute dictionary is required.",
        )

    optional_dicts = (
        "document_result",
        "reconciliation_result",
        "validation_result",
        "payment_validation_result",
        "qpa_input",
        "qpa_rules",
    )
    for field_name in optional_dicts:
        val = parsed.get(field_name)
        if val is not None and not isinstance(val, dict):
            raise HTTPException(
                status_code=400,
                detail=f"{field_name} must be a dictionary when provided.",
            )
    doc_results = parsed.get("document_results")
    if doc_results is not None and not isinstance(doc_results, list):
        raise HTTPException(
            status_code=400,
            detail="document_results must be a list when provided.",
        )

    try:
        result = qpa_validation_agent.validate(
            dispute=dispute,
            document_result=parsed.get("document_result"),
            document_results=doc_results,
            reconciliation_result=parsed.get("reconciliation_result"),
            validation_result=parsed.get("validation_result"),
            payment_validation_result=parsed.get("payment_validation_result"),
            qpa_input=parsed.get("qpa_input"),
            qpa_rules=parsed.get("qpa_rules"),
        )
        return JSONResponse(
            content=decimal_safe_json_value(
                {
                    "success": True,
                    "message": "QPA validation completed.",
                    "data": result,
                }
            )
        )
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="QPA validation input could not be processed.",
        ) from None
    except Exception as exc:
        logger.error("QPA validation failed error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="QPA validation could not be completed.",
        ) from None
