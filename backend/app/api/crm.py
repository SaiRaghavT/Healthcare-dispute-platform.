"""Tenant-scoped APIs for the payer CRM and Negotiation Workspace."""

import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from psycopg2 import Error as PsycopgError

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    ROLE_PERMISSIONS,
    get_current_actor,
    require_all_permissions,
    require_permission,
)
from backend.app.core.llm.llm_config import (
    LLMConfigurationError,
    get_llm_config,
    validate_llm_config,
)
from backend.app.modules.payer_crm.repositories import crm_repository
from backend.app.modules.payer_crm.repositories.crm_repository import (
    CaseNotFoundError,
    InvalidLifecycleStateError,
)
from backend.app.modules.payer_crm.schemas import (
    CloseCaseRequest,
    IdrAuthorizeRequest,
    IdrOutcomeRequest,
    IdrSubmitRequest,
    NegotiationCommunicationRequest,
    NegotiationFailRequest,
    NegotiationOfferRequest,
    OpenNegotiationRequest,
    SettlementFulfillmentRequest,
    SettlementRequest,
)
from backend.app.modules.payer_crm.services import negotiation_service
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    extract_crm_case_governance,
)


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/payer-crm", tags=["Payer CRM"])


class IdrSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idr_entity: str = Field(min_length=2, max_length=200)
    selection_notes: str = Field(default="", max_length=1000)


class IdrEobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    eob_document_ref: str = Field(min_length=2, max_length=256)
    submission_notes: str = Field(default="", max_length=1000)


class ProcessPaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_reference: str = Field(min_length=2, max_length=128)
    notes: str = Field(default="", max_length=1000)


class NotificationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dispute_id: str = Field(min_length=1, max_length=64)
    notification_type: str = Field(default="PROVIDER_UPDATE", min_length=2, max_length=64)
    source: str = Field(default="PROVIDER_PORTAL", min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=200)
    message: str = Field(min_length=2, max_length=2000)
_SAFE_DISPUTE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SAFE_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,256}$")


def _validate_dispute_id(dispute_id: str) -> str:
    if not _SAFE_DISPUTE_ID.fullmatch(dispute_id):
        raise HTTPException(status_code=400, detail="Dispute ID format is invalid.")
    return dispute_id


def _with_allowed_actions(detail: dict[str, Any], actor: AuthenticatedActor) -> dict[str, Any]:
    handoff = detail.get("handoff") if isinstance(detail.get("handoff"), dict) else {}
    return {
        **detail,
        "allowedActions": negotiation_service.compute_allowed_actions(detail, actor),
        "configurationGovernance": extract_crm_case_governance(handoff.get("outputs")),
    }


def _execute_workspace_action(actor: AuthenticatedActor, fn):
    try:
        detail = fn()
        if detail is None:
            raise CaseNotFoundError("CRM dispute case was not found.")
        return _with_allowed_actions(detail, actor)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="CRM dispute case was not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except InvalidLifecycleStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (PsycopgError, RuntimeError, ValueError) as error:
        logger.warning("CRM workspace action failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="CRM workspace action is temporarily unavailable.") from None


@router.get("/me")
def get_crm_actor_context(
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """Return the authenticated caller's subject, tenant ID, role, and granted permissions."""
    return {
        "subject": actor.subject,
        "organization_id": str(actor.organization_id),
        "role": actor.role.value,
        "permissions": sorted(perm.value for perm in ROLE_PERMISSIONS[actor.role]),
    }


@router.get("/disputes")
def list_crm_disputes(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """List existing tenant disputes and their persisted workflow summaries."""
    try:
        disputes = dispute_repository.list_crm_disputes(
            str(actor.organization_id), limit=limit, offset=offset
        )
        handed_ids = crm_repository.get_handed_over_dispute_ids(str(actor.organization_id))
        disputes = [{**d, "handedOverToCrm": d.get("id") in handed_ids} for d in disputes]
    except (PsycopgError, RuntimeError, ValueError) as error:
        logger.warning("CRM dispute list unavailable error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="CRM disputes are temporarily unavailable.") from None
    return {
        "disputes": disputes,
        "limit": limit,
        "offset": offset,
        "has_more": len(disputes) == limit,
    }


@router.get("/llm-status")
def crm_llm_status(
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """Expose safe backend LLM configuration status without returning credentials."""
    del actor
    config = get_llm_config()
    if not config.enabled:
        return {
            "status": "disabled",
            "enabled": False,
            "provider": config.provider,
            "model": config.model,
            "key_configured": bool(config.api_key),
        }
    try:
        validate_llm_config(config)
    except LLMConfigurationError:
        return {
            "status": "invalid",
            "enabled": True,
            "provider": config.provider,
            "model": config.model,
            "key_configured": bool(config.api_key),
            "message": "Backend LLM configuration is incomplete or invalid.",
        }
    return {
        "status": "configured",
        "enabled": True,
        "provider": config.provider,
        "model": config.model,
        "key_configured": bool(config.api_key),
    }


@router.get("/cases")
def list_crm_cases(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_READ, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """List tenant-scoped CRM dispute cases with handoff and negotiation status."""
    try:
        cases = crm_repository.list_crm_cases(
            str(actor.organization_id), limit=limit, offset=offset
        )
    except (PsycopgError, RuntimeError, ValueError) as error:
        logger.warning("CRM case list unavailable error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="CRM cases are temporarily unavailable.") from None
    return {
        "cases": cases,
        "limit": limit,
        "offset": offset,
        "has_more": len(cases) == limit,
    }


@router.get("/cases/{dispute_id}")
def get_crm_case_detail(
    dispute_id: str,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_READ, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Return full Pre-IDR handoff, linked claim, agent outputs, and negotiation history."""
    _validate_dispute_id(dispute_id)
    try:
        detail = crm_repository.get_crm_case_detail(
            dispute_id, str(actor.organization_id)
        )
    except (PsycopgError, RuntimeError, ValueError) as error:
        logger.warning("CRM case detail unavailable error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="CRM case detail is temporarily unavailable.") from None
    if detail is None:
        raise HTTPException(status_code=404, detail="CRM dispute case was not found.")
    return _with_allowed_actions(detail, actor)


@router.post("/cases/{dispute_id}/handoff")
def sync_crm_case_handoff(
    dispute_id: str,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_EXECUTE, Permission.APP_PREIDR)
    ),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    """Idempotently synchronize a dispute and its PY workflow outputs into CRM."""
    _validate_dispute_id(dispute_id)
    if idempotency_key is not None and not _SAFE_IDEMPOTENCY_KEY.fullmatch(idempotency_key):
        raise HTTPException(status_code=400, detail="Idempotency-Key has an invalid format.")
    return _execute_workspace_action(
        actor,
        lambda: crm_repository.sync_case_handoff(
            dispute_id,
            str(actor.organization_id),
            actor_subject=actor.subject,
            idempotency_key=idempotency_key,
        ),
    )


@router.post("/cases/{dispute_id}/negotiation/open")
def open_case_negotiation(
    dispute_id: str,
    payload: OpenNegotiationRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Open human-led negotiation for a reviewed CRM dispute case."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.open_negotiation(
            dispute_id, actor, reason=payload.reason
        ),
    )


@router.post("/cases/{dispute_id}/negotiation/offers")
def record_negotiation_offer(
    dispute_id: str,
    payload: NegotiationOfferRequest,
    actor: AuthenticatedActor = Depends(get_current_actor),
) -> dict[str, Any]:
    """Record a negotiation offer, counteroffer, acceptance, or rejection."""
    _validate_dispute_id(dispute_id)
    perms = ROLE_PERMISSIONS[actor.role]
    if Permission.APP_CRM not in perms:
        raise HTTPException(status_code=403, detail="Insufficient application permissions for Payer CRM.")
    is_provider_entry = payload.action_type in ("PROVIDER_OFFER", "PROVIDER_COUNTEROFFER")
    if is_provider_entry:
        if Permission.WORKFLOW_EXECUTE not in perms and Permission.WORKFLOW_REVIEW not in perms:
            raise HTTPException(status_code=403, detail="Insufficient permissions.")
    elif Permission.WORKFLOW_REVIEW not in perms:
        raise HTTPException(status_code=403, detail="Insufficient permissions.")

    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.record_offer_action(
            dispute_id,
            actor,
            action_type=payload.action_type,
            amount=payload.amount,
            notes=payload.notes,
        ),
    )


@router.post("/cases/{dispute_id}/negotiation/communications")
def record_negotiation_communication(
    dispute_id: str,
    payload: NegotiationCommunicationRequest,
    actor: AuthenticatedActor = Depends(get_current_actor),
) -> dict[str, Any]:
    """Record a timestamped negotiation communication entry."""
    _validate_dispute_id(dispute_id)
    perms = ROLE_PERMISSIONS[actor.role]
    if Permission.WORKFLOW_EXECUTE not in perms and Permission.WORKFLOW_REVIEW not in perms:
        raise HTTPException(status_code=403, detail="Insufficient permissions.")
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.record_communication(
            dispute_id,
            actor,
            party=payload.party,
            channel=payload.channel,
            message=payload.message,
        ),
    )


@router.post("/cases/{dispute_id}/negotiation/fail")
def fail_case_negotiation(
    dispute_id: str,
    payload: NegotiationFailRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Mark open negotiation failed and route to IDR assessment without fabricating PY-16."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.fail_negotiation(
            dispute_id, actor, reason=payload.reason
        ),
    )


@router.post("/cases/{dispute_id}/settlement")
def record_case_settlement(
    dispute_id: str,
    payload: SettlementRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Record an explicitly agreed settlement and human approval."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.record_settlement(
            dispute_id,
            actor,
            settlement_amount=payload.settlement_amount,
            settlement_terms=payload.settlement_terms,
            agreed_by_both_parties=payload.agreed_by_both_parties,
            notes=payload.notes,
        ),
    )


@router.post("/cases/{dispute_id}/settlement/fulfill")
def fulfill_case_settlement(
    dispute_id: str,
    payload: SettlementFulfillmentRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Record settlement fulfillment confirmation."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.fulfill_settlement(
            dispute_id,
            actor,
            fulfillment_reference=payload.fulfillment_reference,
            notes=payload.notes,
        ),
    )


@router.post("/cases/{dispute_id}/idr/authorize")
def authorize_case_idr(
    dispute_id: str,
    payload: IdrAuthorizeRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Require explicit human reviewer authorization prior to IDR submission."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.authorize_idr(
            dispute_id,
            actor,
            human_authorized=payload.human_authorized,
            authorization_reason=payload.authorization_reason,
        ),
    )


@router.post("/cases/{dispute_id}/idr/submit")
def submit_case_idr(
    dispute_id: str,
    payload: IdrSubmitRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Record human-confirmed IDR submission after prior authorization."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.submit_idr(
            dispute_id,
            actor,
            confirm_human_submission=payload.confirm_human_submission,
            idr_reference=payload.idr_reference,
            submission_notes=payload.submission_notes,
        ),
    )


@router.post("/cases/{dispute_id}/idr/outcome")
def record_case_idr_outcome(
    dispute_id: str,
    payload: IdrOutcomeRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Record the IDR determination outcome and update CRM dispute status."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.record_idr_outcome(
            dispute_id,
            actor,
            outcome=payload.outcome,
            determination_amount=payload.determination_amount,
            determination_notes=payload.determination_notes,
        ),
    )


@router.post("/cases/{dispute_id}/close")
def close_crm_case(
    dispute_id: str,
    payload: CloseCaseRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Explicitly close a dispute case after settlement fulfillment or IDR determination."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.close_case(
            dispute_id, actor, closure_notes=payload.closure_notes
        ),
    )



@router.post("/cases/{dispute_id}/idr/select")
def select_case_idr_entity(
    dispute_id: str,
    payload: IdrSelectRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Record 4-day IDR entity selection for an escalated CRM dispute case."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.select_idr_entity(
            dispute_id,
            actor,
            idr_entity=payload.idr_entity,
            selection_notes=payload.selection_notes,
        ),
    )


@router.post("/cases/{dispute_id}/idr/eob")
def submit_case_idr_eob(
    dispute_id: str,
    payload: IdrEobRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Associate and submit EOB documentation for an IDR case."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.submit_idr_eob(
            dispute_id,
            actor,
            eob_document_ref=payload.eob_document_ref,
            submission_notes=payload.submission_notes,
        ),
    )


@router.post("/cases/{dispute_id}/payment/process")
def process_crm_case_payment(
    dispute_id: str,
    payload: ProcessPaymentRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Process simulated payment & remittance after settlement or IDR determination."""
    _validate_dispute_id(dispute_id)
    return _execute_workspace_action(
        actor,
        lambda: negotiation_service.process_case_payment(
            dispute_id,
            actor,
            payment_reference=payload.payment_reference,
            notes=payload.notes,
        ),
    )


@router.get("/notifications")
def list_crm_notifications(
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_READ, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """List tenant-scoped provider and deadline notifications for Payer CRM."""
    notifications = negotiation_service.list_notifications(
        str(actor.organization_id), status_filter=status, limit=limit
    )
    return {"notifications": notifications}


@router.post("/notifications", status_code=201)
def create_crm_notification(
    payload: NotificationCreateRequest,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Receive or record a provider/system notification for a handed-over CRM case."""
    _validate_dispute_id(payload.dispute_id)
    try:
        return negotiation_service.create_notification(
            payload.dispute_id,
            actor,
            notification_type=payload.notification_type,
            source=payload.source,
            title=payload.title,
            message=payload.message,
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="CRM dispute case was not found.") from None


@router.post("/notifications/{notification_id}/acknowledge")
def acknowledge_crm_notification(
    notification_id: str,
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_REVIEW, Permission.APP_CRM)
    ),
) -> dict[str, Any]:
    """Acknowledge a CRM notification."""
    try:
        return negotiation_service.acknowledge_notification(notification_id, actor)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Notification was not found.") from None


@router.post("/deadlines/evaluate")
def evaluate_crm_deadlines(
    actor: AuthenticatedActor = Depends(
        require_all_permissions(Permission.WORKFLOW_READ, Permission.APP_CRM)
    ),
) -> dict[str, int]:
    """Evaluate 30-day negotiation and 4-day IDR selection deadlines for the tenant."""
    return negotiation_service.evaluate_deadlines(str(actor.organization_id))
