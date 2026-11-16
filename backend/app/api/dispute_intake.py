from typing import Any

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg2 import Error as PsycopgError

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.agents.dispute_intake_agent import (
    DisputeIntakeAgent,
)
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.services.intake_service import validate_intake
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    parse_json_with_decimals,
)


router = APIRouter(
    prefix="/api/payer-preidr/disputes",
    tags=["PY-01 Dispute Intake"],
)

dispute_intake_agent = DisputeIntakeAgent()
logger = logging.getLogger(__name__)


@router.post("/intake", status_code=201)
async def register_dispute(
    request: Request,
    payload: dict[str, Any],
    actor: AuthenticatedActor = Depends(require_permission(Permission.DISPUTE_INTAKE)),
):
    """Register and persist a healthcare dispute through PY-01."""

    try:
        payload = parse_json_with_decimals(await request.body())
        # Validate before querying PostgreSQL so malformed dates/numbers are
        # client errors instead of misleading database availability failures.
        validation_errors = validate_intake(payload)
        if validation_errors:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "Dispute intake validation failed.",
                    "validation_errors": validation_errors,
                },
            )

        existing_disputes = dispute_repository.find_existing_disputes(
            payload,
            str(actor.organization_id),
        )

        result = dispute_intake_agent.register(
            payload=payload,
            existing_disputes=existing_disputes,
            audit_actor=actor.subject,
        )

        if result.validation_errors:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "Dispute intake validation failed.",
                    "validation_errors": list(result.validation_errors),
                },
            )

        if result.duplicates:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "A duplicate dispute was detected.",
                    "duplicates": [dict(item) for item in result.duplicates],
                },
            )

        if result.dispute is None:
            raise HTTPException(
                status_code=500,
                detail="Dispute registration did not produce a result.",
            )

        dispute_repository.save_dispute(
            result.dispute,
            organization_id=str(actor.organization_id),
        )

        return JSONResponse(
            status_code=201,
            content=decimal_safe_json_value({
                "success": True,
                "message": (
                    "Dispute intake created. Additional information is required."
                    if result.missing_fields
                    else "Dispute registered successfully."
                ),
                "data": {
                    "dispute": result.dispute,
                    "missing_fields": list(result.missing_fields),
                    "validation_errors": list(result.validation_errors),
                    "duplicate_check": {
                        "status": result.duplicate_check_status,
                        "matching_records": len(existing_disputes),
                        "review_required": result.duplicate_check_review_required,
                    },
                },
            }),
        )

    except HTTPException:
        raise

    except dispute_repository.DuplicateDisputeError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "A duplicate dispute was detected.",
                "duplicates": exc.matches,
            },
        )

    except (PsycopgError, RuntimeError):
        raise HTTPException(
            status_code=503,
            detail="Dispute intake is temporarily unavailable because database access failed.",
        )
    except Exception as exc:
        logger.error(
            "Unexpected dispute intake failure error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Dispute intake could not be completed.",
        )
