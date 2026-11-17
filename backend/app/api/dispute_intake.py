import hashlib
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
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

_SAFE_KEY = re.compile(r"^[A-Za-z0-9_\-:.]{1,256}$")
dispute_intake_agent = DisputeIntakeAgent()
logger = logging.getLogger(__name__)


@router.post("/intake", status_code=201)
async def register_dispute(
    request: Request,
    payload: dict[str, Any],
    actor: AuthenticatedActor = Depends(require_permission(Permission.DISPUTE_INTAKE)),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Register and persist a healthcare dispute through PY-01."""

    try:
        body_bytes = await request.body()
        payload = parse_json_with_decimals(body_bytes)

        if idempotency_key is not None:
            if not _SAFE_KEY.fullmatch(idempotency_key):
                raise HTTPException(
                    status_code=400,
                    detail="Idempotency-Key has an invalid format.",
                )

        canonical_body = json.dumps(
            payload,
            default=decimal_safe_json_value,
            sort_keys=True,
        ).encode("utf-8")
        request_hash = hashlib.sha256(canonical_body).hexdigest()

        if idempotency_key is not None:
            existing_record = dispute_repository.find_dispute_by_idempotency_key(
                idempotency_key=idempotency_key,
                organization_id=str(actor.organization_id),
            )
            if existing_record:
                if existing_record.get("request_hash") != request_hash:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "message": "The idempotency key has already been used for a different request.",
                        },
                    )
                return JSONResponse(
                    status_code=201,
                    content=decimal_safe_json_value({
                        "success": True,
                        "message": "Dispute registered successfully.",
                        "data": {
                            "dispute": existing_record["dispute"],
                            "missing_fields": [],
                            "validation_errors": [],
                            "duplicate_check": {
                                "status": "COMPLETED",
                                "matching_records": 0,
                                "review_required": False,
                            },
                        },
                    }),
                )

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
            idempotency_key=idempotency_key,
            request_hash=request_hash,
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

    except dispute_repository.IdempotencyConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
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
