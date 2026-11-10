from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.modules.payer_preidr.agents.data_validation_agent import (
    data_validation_agent,
)


router = APIRouter(
    prefix="/api/payer-preidr/validation",
    tags=["PY-04 Data Validation"],
)


@router.post("/validate")
@router.post("/run")
async def run_data_validation(
    payload: dict[str, Any],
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

        return {
            "success": True,
            "message": "Dispute package validation completed.",
            "data": result,
        }

    except (ValueError, TypeError) as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        ) from error
