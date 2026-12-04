"""Authenticated claim lifecycle APIs. Payment execution is simulation only."""

import logging
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from psycopg2 import Error as PsycopgError
from psycopg2.errors import UniqueViolation

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_all_permissions,
    require_permission,
)
from backend.app.core.database import get_db_connection
from backend.app.modules.claim_lifecycle import repository
from backend.app.modules.claim_lifecycle.graph import claim_workflow
from backend.app.modules.claim_lifecycle.schemas import AdjudicationInput, ClaimSubmission
from backend.app.modules.payer_preidr.agents.dispute_intake_agent import DisputeIntakeAgent
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.services.intake_service import validate_intake

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/claims", tags=["Claim Lifecycle"])


class DisputeInitiation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_formally_initiates: bool
    reason: str = Field(min_length=3, max_length=2000)
    amount_in_dispute: Decimal = Field(gt=0, le=Decimal("9999999999.99"))
    received_date: date
    deadline: date
    assigned_reviewer: str = Field(min_length=1, max_length=128)


class ProviderAgreementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: str = Field(default="Provider agreed with payment.", max_length=1000)


def _public(value: Any):
    if isinstance(value, Decimal):
        return format(value, ".2f")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _public(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_public(item) for item in value]
    return value


def _load_claim_or_404(claim_id: UUID, actor: AuthenticatedActor) -> dict:
    try:
        result = repository.get_claim(str(claim_id), str(actor.organization_id))
    except (PsycopgError, RuntimeError, ValueError):
        logger.warning("Claim lookup unavailable error_type=database")
        raise HTTPException(status_code=503, detail="Claim data is temporarily unavailable.") from None
    if result is None:
        raise HTTPException(status_code=404, detail="Claim was not found.")
    return result


async def _run_graph(state: dict) -> dict:
    try:
        return await claim_workflow.ainvoke(state)
    except (PsycopgError, RuntimeError, ValueError):
        logger.warning("Claim lifecycle workflow unavailable error_type=processing")
        raise HTTPException(status_code=503, detail="Claim processing is temporarily unavailable.") from None


@router.get("")
def list_claims(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_READ)),
) -> dict[str, Any]:
    try:
        claims = repository.list_claims(str(actor.organization_id), limit=limit, offset=offset)
    except (PsycopgError, RuntimeError, ValueError):
        raise HTTPException(status_code=503, detail="Claims are temporarily unavailable.") from None
    return {"claims": claims, "limit": limit, "offset": offset, "has_more": len(claims) == limit}


@router.post("", status_code=201)
async def submit_claim(
    payload: ClaimSubmission,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_SUBMIT)),
) -> dict[str, Any]:
    claim = payload.model_dump(mode="json")
    try:
        claim_id, workflow_id = repository.create_claim(claim, str(actor.organization_id), actor.subject)
        result = await _run_graph({
            "claim_id": claim_id, "workflow_id": workflow_id,
            "organization_id": str(actor.organization_id), "claim": claim,
            "claim_status": "SUBMITTED",
            "agent_status": {"CL-01": "PENDING", "CL-02": "PENDING", "CL-03": "PENDING"},
            "current_stage": "CL-01", "errors": [], "actor": actor.subject,
            "start_stage": "CL-01",
        })
    except UniqueViolation:
        raise HTTPException(status_code=409, detail="A claim with this number already exists in your organization.") from None
    except HTTPException:
        raise
    except (PsycopgError, RuntimeError, ValueError):
        raise HTTPException(status_code=503, detail="Claim intake could not be persisted.") from None
    return _public({"claim_id": claim_id, "workflow_id": workflow_id, **result})


@router.get("/dashboard")
def claim_dashboard(
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_READ)),
) -> dict[str, Any]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("""SELECT
                (SELECT COUNT(*) FROM claims WHERE organization_id=%s),
                (SELECT COUNT(*) FROM claims WHERE organization_id=%s AND status='SUBMITTED'),
                (SELECT COUNT(*) FROM claims WHERE organization_id=%s AND status='VALIDATED'),
                (SELECT COUNT(*) FROM claims WHERE organization_id=%s AND status='ADJUDICATED'),
                (SELECT COUNT(*) FROM simulated_claim_payments WHERE organization_id=%s),
                (SELECT COUNT(*) FROM claim_remittances WHERE organization_id=%s),
                (SELECT COUNT(*) FROM disputes WHERE organization_id=%s),
                (SELECT COUNT(*) FROM claims WHERE organization_id=%s AND status NOT IN ('CLOSED_AGREED','DISPUTED')),
                (SELECT COUNT(*) FROM workflow_executions WHERE organization_id=%s AND overall_status IN ('PENDING','RUNNING')),
                (SELECT COUNT(*) FROM disputes d
                 WHERE d.organization_id=%s
                   AND EXISTS (
                       SELECT 1 FROM workflow_executions w
                       WHERE w.dispute_id=d.id AND w.organization_id=d.organization_id AND w.overall_status='COMPLETED'
                   )
                   AND NOT EXISTS (
                       SELECT 1 FROM crm_dispute_cases c
                       WHERE c.dispute_id=d.id AND c.organization_id=d.organization_id
                   )),
                (SELECT COUNT(*) FROM crm_dispute_cases WHERE organization_id=%s)""", (actor.organization_id,) * 11)
            row = cursor.fetchone()
        return {"claims": row[0], "submitted": row[1], "validated": row[2], "adjudicated": row[3],
                "simulated_payments": row[4], "remittances": row[5], "disputes": row[6],
                "pending_claims": row[7], "under_assessment": row[8],
                "ready_for_handover": row[9], "handed_over_to_crm": row[10]}
    except (PsycopgError, RuntimeError):
        raise HTTPException(status_code=503, detail="CRM dashboard is temporarily unavailable.") from None
    finally:
        connection.close()


@router.get("/payments")
def list_claim_payments(
    limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_READ)),
):
    try:
        rows = repository.list_financial_records("simulated_claim_payments", str(actor.organization_id), limit=limit, offset=offset)
        return {"payments": rows, "limit": limit, "offset": offset, "has_more": len(rows) == limit}
    except (PsycopgError, RuntimeError, ValueError):
        raise HTTPException(status_code=503, detail="Payments are temporarily unavailable.") from None


@router.get("/remittances")
def list_claim_remittances(
    limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_READ)),
):
    try:
        rows = repository.list_financial_records("claim_remittances", str(actor.organization_id), limit=limit, offset=offset)
        return {"remittances": rows, "limit": limit, "offset": offset, "has_more": len(rows) == limit}
    except (PsycopgError, RuntimeError, ValueError):
        raise HTTPException(status_code=503, detail="Remittances are temporarily unavailable.") from None


@router.get("/{claim_id}")
def get_claim(
    claim_id: UUID,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_READ)),
):
    return _public(_load_claim_or_404(claim_id, actor))


@router.post("/{claim_id}/adjudicate")
async def adjudicate_claim(
    claim_id: UUID,
    payload: AdjudicationInput,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_ADJUDICATE)),
):
    state = _load_claim_or_404(claim_id, actor)
    if state["claim_status"] != "VALIDATED":
        raise HTTPException(status_code=409, detail="Only validated claims can be adjudicated.")
    state.update({"actor": actor.subject, "adjudication_input": payload.model_dump(mode="json"),
                  "run_adjudication": True, "simulate_payment": False, "start_stage": "CL-02"})
    result = await _run_graph(state)
    if result["agent_status"].get("CL-02") != "COMPLETED":
        raise HTTPException(status_code=422, detail=result.get("errors", [{"code": "ADJUDICATION_FAILED"}])[0])
    return _public(result)


@router.post("/{claim_id}/process-payment")
async def simulate_claim_payment(
    claim_id: UUID,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_PAYMENT_SIMULATE)),
):
    state = _load_claim_or_404(claim_id, actor)
    if state["claim_status"] != "ADJUDICATED":
        raise HTTPException(status_code=409, detail="Only adjudicated claims can enter simulated payment processing.")
    state.update({"actor": actor.subject, "simulate_payment": True, "start_stage": "CL-03"})
    return _public(await _run_graph(state))


@router.post("/{claim_id}/initiate-dispute", status_code=201)
def initiate_claim_dispute(
    claim_id: UUID,
    payload: DisputeInitiation,
    actor: AuthenticatedActor = Depends(require_permission(Permission.CLAIM_DISPUTE_INITIATE)),
):
    if payload.provider_formally_initiates is not True:
        raise HTTPException(status_code=400, detail="Provider formal initiation is required.")
    state = _load_claim_or_404(claim_id, actor)
    if state["claim_status"] != "REMITTANCE_GENERATED":
        raise HTTPException(status_code=409, detail="A dispute can be initiated only after claim remittance is generated.")
    if state.get("dispute_id"):
        raise HTTPException(status_code=409, detail="This claim already has a linked dispute.")
    claim, adjudication, payment = state["claim"], state["adjudication_result"], state["payment_result"]
    total_billed = sum((Decimal(str(line["billed_amount"])) for line in claim["lines"]), Decimal("0"))
    total_allowed = Decimal(str(adjudication["total_allowed"]))
    intake = {
        "claimId": claim["claim_number"], "provider": claim["provider_name"], "member": claim["member_id"],
        "serviceDate": claim["service_date"], "receivedDate": payload.received_date.isoformat(),
        "deadline": payload.deadline.isoformat(), "assignedUser": payload.assigned_reviewer,
        "amount": str(payload.amount_in_dispute), "billedAmount": str(total_billed),
        "allowedAmount": str(total_allowed), "paidAmount": str(payment["payment_amount"]),
        "adjustments": str(max(total_billed-total_allowed, Decimal("0"))),
        "memberResponsibility": str(adjudication["member_responsibility"]), "reason": payload.reason,
        "claimType": claim["claim_type"], "placeOfService": "", "priority": "Normal",
        "claim": {
            "claimRecordId": str(claim_id),
            "diagnosisCodes": sorted({code for line in claim["lines"] for code in line.get("diagnosis_codes", [])}),
            "procedureCodes": sorted({line["procedure_code"] for line in claim["lines"]}),
            "adjudication": adjudication, "paymentSimulation": payment,
            "remittance": payment["remittance"],
        },
    }
    errors = validate_intake(intake)
    if errors:
        raise HTTPException(status_code=422, detail={"message": "Dispute intake requires correction.", "errors": errors})
    try:
        existing = dispute_repository.find_existing_disputes(intake, str(actor.organization_id))
        registration = DisputeIntakeAgent().register(intake, existing, audit_actor=actor.subject)
        if registration.validation_errors:
            raise HTTPException(status_code=422, detail=registration.validation_errors)
        if registration.duplicates or registration.dispute is None:
            raise HTTPException(status_code=409, detail="A matching dispute already exists.")
        dispute_repository.save_dispute(registration.dispute, organization_id=str(actor.organization_id), claim_record_id=str(claim_id))
        repository.mark_dispute_initiated(str(claim_id), str(actor.organization_id), str(registration.dispute["id"]), actor.subject)
    except HTTPException:
        raise
    except (PsycopgError, RuntimeError, ValueError):
        raise HTTPException(status_code=503, detail="Formal dispute initiation could not be recorded.") from None
    return _public({"dispute": registration.dispute, "claim_record_id": str(claim_id), "formal_initiation_recorded": True})


@router.post("/{claim_id}/provider-agree")
def record_provider_agreement(
    claim_id: UUID,
    payload: ProviderAgreementRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.CLAIM_DISPUTE_INITIATE, Permission.APP_PREIDR)
    ),
):
    """Record provider agreement with payment and close claim without CRM handover."""
    state = _load_claim_or_404(claim_id, actor)
    if state["claim_status"] != "REMITTANCE_GENERATED":
        raise HTTPException(
            status_code=409,
            detail="Provider agreement can be recorded only after claim remittance is generated.",
        )
    if state.get("dispute_id"):
        raise HTTPException(status_code=409, detail="This claim already has a linked dispute.")
    try:
        repository.mark_provider_agreed(
            str(claim_id), str(actor.organization_id), actor.subject, payload.notes
        )
    except (PsycopgError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return _public(_load_claim_or_404(claim_id, actor))
