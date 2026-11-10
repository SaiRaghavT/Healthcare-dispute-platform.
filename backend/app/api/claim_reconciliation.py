from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.modules.payer_preidr.agents.claim_reconciliation_agent import (
    claim_reconciliation_agent,
)


router = APIRouter(
    prefix="/api/payer-preidr/reconciliation",
    tags=["PY-03 Claim Reconciliation"],
)


@router.post("/run")
async def run_claim_reconciliation(
    payload: dict[str, Any],
):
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

        return {
            "success": True,
            "message": "Claim reconciliation completed.",
            "data": result,
        }

    except (ValueError, TypeError) as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        ) from error