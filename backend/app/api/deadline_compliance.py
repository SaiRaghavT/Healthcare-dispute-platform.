"""PY-08 Deadline & Compliance API endpoint."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.agents.deadline_compliance_agent import (
    deadline_compliance_agent,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/deadlines",
    tags=["PY-08 Deadline & Compliance"],
)
logger = logging.getLogger(__name__)


@router.post("/run")
async def run_deadline_compliance(
    request: Request,
    payload: dict[str, Any],
    _actor: AuthenticatedActor = Depends(
        require_permission(Permission.DISPUTE_VALIDATION)
    ),
):
    """Run PY-08 Deadline & Compliance assessment."""
    del payload
    parsed = parse_json_with_decimals(await request.body())
    dispute = parsed.get("dispute")
    if not isinstance(dispute, dict):
        raise HTTPException(
            status_code=400,
            detail="A valid dispute dictionary is required.",
        )

    for field_name in (
        "document_result",
        "reconciliation_result",
        "validation_result",
        "qpa_validation_result",
        "payment_validation_result",
        "eligibility_pathway_result",
        "deadline_input",
        "deadline_rules",
    ):
        val = parsed.get(field_name)
        if val is not None and not isinstance(val, dict):
            raise HTTPException(
                status_code=400,
                detail=f"{field_name} must be a dictionary when provided.",
            )
    for list_field in ("document_results", "crm_events"):
        val = parsed.get(list_field)
        if val is not None and not isinstance(val, list):
            raise HTTPException(
                status_code=400,
                detail=f"{list_field} must be a list when provided.",
            )

    try:
        result = deadline_compliance_agent.evaluate(
            dispute=dispute,
            document_result=parsed.get("document_result"),
            document_results=parsed.get("document_results"),
            reconciliation_result=parsed.get("reconciliation_result"),
            validation_result=parsed.get("validation_result"),
            qpa_validation_result=parsed.get("qpa_validation_result"),
            payment_validation_result=parsed.get("payment_validation_result"),
            eligibility_pathway_result=parsed.get("eligibility_pathway_result"),
            deadline_input=parsed.get("deadline_input"),
            deadline_rules=parsed.get("deadline_rules"),
            crm_events=parsed.get("crm_events"),
        )
        return JSONResponse(
            content=decimal_safe_json_value(
                {
                    "success": True,
                    "message": "Deadline and compliance assessment completed.",
                    "data": result,
                }
            )
        )
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="Deadline and compliance input could not be processed.",
        ) from None
    except Exception as exc:
        logger.error("Deadline evaluation failed error_type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Deadline and compliance assessment could not be completed.",
        ) from None
