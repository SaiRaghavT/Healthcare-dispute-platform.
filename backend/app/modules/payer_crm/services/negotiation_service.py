"""Human-controlled negotiation, settlement, and IDR lifecycle for Payer CRM."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from typing import Any
from uuid import UUID, uuid4

from backend.app.core.authorization import AuthenticatedActor, Permission, ROLE_PERMISSIONS
from backend.app.core.database import get_db_connection
from backend.app.modules.payer_crm.repositories import crm_repository
from backend.app.modules.payer_crm.repositories.crm_repository import (
    CaseNotFoundError,
    InvalidLifecycleStateError,
    _append_dispute_audit_in_cursor,
    _append_negotiation_event_in_cursor,
    _dispute_dict_from_row,
    _load_dispute_row,
    _load_workflow_bundle,
    upsert_case_in_cursor,
)
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS

NEGOTIATION_DEADLINE_DAYS = max(1, int(os.getenv("NEGOTIATION_DEADLINE_DAYS", "30")))
IDR_SELECTION_DEADLINE_DAYS = max(1, int(os.getenv("IDR_SELECTION_DEADLINE_DAYS", "4")))
DEADLINE_WARNING_DAYS = max(1, int(os.getenv("DEADLINE_WARNING_DAYS", "3")))


def _ensure_case_row_in_cursor(cursor, dispute_id: str, organization_id: str, actor: AuthenticatedActor):
    tenant_uuid = UUID(organization_id)
    dispute_row = _load_dispute_row(cursor, dispute_id, tenant_uuid)
    if dispute_row is None:
        raise CaseNotFoundError("Dispute was not found.")

    cursor.execute(
        """
        SELECT id, handoff_status, negotiation_status, idr_status,
               settlement_amount, settlement_fulfillment_status,
               idr_authorized_by, idr_submitted_by, idr_determination_outcome,
               closed_at, workflow_execution_id
        FROM crm_dispute_cases
        WHERE dispute_id = %s AND organization_id = %s
        FOR UPDATE
        """,
        (dispute_id, tenant_uuid),
    )
    row = cursor.fetchone()
    if row is None:
        dispute = _dispute_dict_from_row(dispute_row)
        wf_bundle = _load_workflow_bundle(cursor, dispute_id, dispute_row[22], tenant_uuid)
        upsert_case_in_cursor(
            cursor,
            dispute=dispute,
            organization_id=organization_id,
            source_event="WORKSPACE_INIT",
            workflow_execution_id=wf_bundle["workflow_id"] if wf_bundle else None,
            claim_record_id=dispute["claimRecordId"],
            workflow_state=wf_bundle["workflow_state"] if wf_bundle else None,
            agent_status=wf_bundle["agent_status"] if wf_bundle else None,
            workflow_status=wf_bundle["overall_status"] if wf_bundle else "REGISTERED",
            errors=wf_bundle["errors"] if wf_bundle else [],
            trace_id=wf_bundle["trace_id"] if wf_bundle else None,
            actor_subject=actor.subject,
        )
        cursor.execute(
            """
            SELECT id, handoff_status, negotiation_status, idr_status,
                   settlement_amount, settlement_fulfillment_status,
                   idr_authorized_by, idr_submitted_by, idr_determination_outcome,
                   closed_at, workflow_execution_id
            FROM crm_dispute_cases
            WHERE dispute_id = %s AND organization_id = %s
            FOR UPDATE
            """,
            (dispute_id, tenant_uuid),
        )
        row = cursor.fetchone()

    wf_bundle = _load_workflow_bundle(
        cursor, dispute_id, row[10] if row and row[10] else dispute_row[22], tenant_uuid
    )
    return {
        "case_id": row[0],
        "handoff_status": row[1],
        "negotiation_status": row[2],
        "idr_status": row[3],
        "settlement_amount": row[4],
        "settlement_fulfillment_status": row[5],
        "idr_authorized_by": row[6],
        "idr_submitted_by": row[7],
        "idr_determination_outcome": row[8],
        "closed_at": row[9],
        "review_lifecycle": (
            wf_bundle["workflow_state"].get("review_lifecycle") if wf_bundle else None
        ),
    }


def compute_allowed_actions(detail: dict[str, Any], actor: AuthenticatedActor) -> list[str]:
    perms = ROLE_PERMISSIONS[actor.role]
    if Permission.WORKFLOW_READ not in perms:
        return []
    case = detail["case"]
    neg_status = case["negotiationStatus"]
    idr_status = case["idrStatus"]
    fulfillment = case["settlementFulfillmentStatus"]
    payment_status = case.get("paymentStatus") or "NOT_APPLICABLE"
    can_review = Permission.WORKFLOW_REVIEW in perms
    can_execute = Permission.WORKFLOW_EXECUTE in perms

    actions: list[str] = []
    if neg_status == "CLOSED" or idr_status == "CLOSED":
        return actions

    if can_execute or can_review:
        actions.append("RECORD_COMMUNICATION")

    if neg_status == "NOT_STARTED" and can_review:
        review_status = (detail.get("reviewLifecycle") or {}).get("status")
        if review_status != "REJECTED":
            actions.append("OPEN_NEGOTIATION")

    if neg_status in ("OPEN", "COUNTEROFFER_PENDING"):
        if can_execute or can_review:
            actions.append("RECORD_PROVIDER_OFFER")
        if can_review:
            actions.extend(["SUBMIT_PAYER_OFFER", "ACCEPT_OFFER", "REJECT_OFFER", "RECORD_SETTLEMENT", "FAIL_NEGOTIATION"])

    if neg_status == "AGREEMENT_REACHED" and fulfillment == "PENDING" and can_review:
        actions.append("FULFILL_SETTLEMENT")

    if (
        (neg_status == "AGREEMENT_REACHED" and fulfillment == "FULFILLED")
        or (
            idr_status == "DETERMINATION_RECORDED"
            and payment_status in ("PROCESSED", "COMPLETED")
        )
    ) and can_review:
        actions.append("CLOSE_CASE")

    if neg_status == "FAILED" and idr_status in (
        "READINESS_PENDING",
        "READY_FOR_AUTHORIZATION",
        "IDR_SELECTION",
        "EOB_SUBMITTED",
    ) and can_review:
        actions.append("AUTHORIZE_IDR")

    if neg_status == "FAILED" and idr_status in (
        "READINESS_PENDING",
        "READY_FOR_AUTHORIZATION",
        "AUTHORIZED",
    ) and can_review:
        actions.append("SELECT_IDR_ENTITY")

    if neg_status == "FAILED" and idr_status == "IDR_SELECTION" and can_review:
        actions.append("SUBMIT_IDR_EOB")

    if idr_status == "EOB_SUBMITTED" and case.get("idrAuthorizedBy") and can_review:
        actions.append("SUBMIT_IDR")

    if idr_status == "SUBMITTED" and can_review:
        actions.append("RECORD_IDR_OUTCOME")

    if (
        can_review
        and payment_status not in ("PROCESSED", "COMPLETED")
        and idr_status == "DETERMINATION_RECORDED"
    ):
        actions.append("PROCESS_PAYMENT")

    return actions


def open_negotiation(dispute_id: str, actor: AuthenticatedActor, *, reason: str) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] != "NOT_STARTED":
                    raise InvalidLifecycleStateError(
                        f"Negotiation cannot be opened from status '{state['negotiation_status']}'."
                    )
                review = state.get("review_lifecycle") or {}
                if review.get("status") == "REJECTED":
                    raise InvalidLifecycleStateError(
                        "Cannot open negotiation on a rejected workflow review without resubmission."
                    )
                now = datetime.now(timezone.utc)
                deadline_at = now + timedelta(days=NEGOTIATION_DEADLINE_DAYS)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = 'OPEN',
                        handoff_status = 'OPEN_NEGOTIATION',
                        negotiation_started_at = %s,
                        negotiation_deadline_at = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (now, deadline_at, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'Open Negotiation',
                        status = 'Negotiation Active',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="NEGOTIATION_OPENED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=reason.strip(),
                    decision="OPEN",
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Open negotiation initiated: {reason.strip()}",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def record_offer_action(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    action_type: str,
    amount: Decimal | None,
    notes: str,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    is_provider_entry = action_type in ("PROVIDER_OFFER", "PROVIDER_COUNTEROFFER")
    if not is_provider_entry and Permission.WORKFLOW_REVIEW not in ROLE_PERMISSIONS[actor.role]:
        raise PermissionError("Reviewer or administrator authority is required for payer offer decisions.")

    if action_type in ("PAYER_OFFER", "PAYER_COUNTEROFFER", "PROVIDER_OFFER", "PROVIDER_COUNTEROFFER") and amount is None:
        raise InvalidLifecycleStateError("Offer and counteroffer actions require a positive amount.")

    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] not in ("OPEN", "COUNTEROFFER_PENDING"):
                    raise InvalidLifecycleStateError(
                        f"Negotiation offers cannot be recorded while negotiation status is '{state['negotiation_status']}'."
                    )

                if action_type in ("ACCEPT", "REJECT"):
                    cursor.execute(
                        """
                        SELECT event_type, party
                        FROM crm_negotiation_events
                        WHERE case_id = %s AND organization_id = %s
                          AND event_type IN ('OFFER', 'COUNTEROFFER', 'RESPONSE_ACCEPT', 'RESPONSE_REJECT')
                        ORDER BY created_at DESC, id DESC
                        LIMIT 1
                        """,
                        (state["case_id"], tenant_uuid),
                    )
                    latest_offer_action = cursor.fetchone()
                    if (
                        latest_offer_action is None
                        or latest_offer_action[0] not in ("OFFER", "COUNTEROFFER")
                        or latest_offer_action[1] != "PROVIDER"
                    ):
                        raise InvalidLifecycleStateError(
                            "There is no unanswered provider offer to accept or reject."
                        )

                event_map = {
                    "PAYER_OFFER": ("OFFER", "PAYER", "OPEN", "Negotiation Active"),
                    "PAYER_COUNTEROFFER": ("COUNTEROFFER", "PAYER", "COUNTEROFFER_PENDING", "Awaiting Provider Response"),
                    "PROVIDER_OFFER": ("OFFER", "PROVIDER", "COUNTEROFFER_PENDING", "Provider Offer Pending Review"),
                    "PROVIDER_COUNTEROFFER": ("COUNTEROFFER", "PROVIDER", "COUNTEROFFER_PENDING", "Provider Counteroffer Pending Review"),
                    "ACCEPT": ("RESPONSE_ACCEPT", "REVIEWER", "OPEN", "Offer Accepted Pending Settlement"),
                    "REJECT": ("RESPONSE_REJECT", "REVIEWER", "OPEN", "Offer Rejected; Negotiation Open"),
                }
                event_type, party, next_neg_status, dispute_status = event_map[action_type]
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (next_neg_status, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET status = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_status, dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type=event_type,
                    party=party,
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    amount=amount,
                    message=notes.strip(),
                    decision=action_type,
                    metadata=(
                        {"delivery_status": "CRM_ONLY_POC", "intended_recipient": "PROVIDER"}
                        if action_type == "PAYER_COUNTEROFFER"
                        else None
                    ),
                )
                amount_text = f" (${amount:.2f})" if amount is not None else ""
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Negotiation {action_type}{amount_text}: {notes.strip()}",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def record_communication(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    party: str,
    channel: str,
    message: str,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] == "CLOSED":
                    raise InvalidLifecycleStateError("Cannot log communications on a closed dispute case.")
                now = datetime.now(timezone.utc)
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="COMMUNICATION",
                    party=party,
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=message.strip(),
                    metadata={"channel": channel},
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Negotiation communication ({party}/{channel}): {message.strip()[:160]}",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def record_settlement(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    settlement_amount: Decimal,
    settlement_terms: str,
    agreed_by_both_parties: bool,
    notes: str | None = None,
) -> dict[str, Any]:
    if agreed_by_both_parties is not True:
        raise InvalidLifecycleStateError(
            "Explicit confirmation that both parties agreed is required before recording a settlement."
        )
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] not in ("OPEN", "COUNTEROFFER_PENDING"):
                    raise InvalidLifecycleStateError(
                        f"Cannot record settlement when negotiation status is '{state['negotiation_status']}'."
                    )
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = 'AGREEMENT_REACHED',
                        handoff_status = 'SETTLED',
                        settlement_amount = %s,
                        settlement_terms = %s,
                        settlement_approved_by = %s,
                        settlement_approved_at = %s,
                        settlement_fulfillment_status = 'PENDING',
                        negotiation_completed_at = %s,
                        payment_status = 'PENDING',
                        payment_amount = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        settlement_amount,
                        settlement_terms.strip(),
                        actor.subject,
                        now,
                        now,
                        settlement_amount,
                        state["case_id"],
                        tenant_uuid,
                    ),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'Payment & Closure',
                        status = 'Payment Pending',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="SETTLEMENT_RECORDED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    amount=settlement_amount,
                    message=notes.strip() if notes else settlement_terms.strip(),
                    decision="AGREEMENT_REACHED",
                    metadata={
                        "settlement_terms": settlement_terms.strip(),
                        "agreed_by_both_parties": True,
                        "fulfillment_status": "PENDING",
                    },
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Settlement approved (${settlement_amount:.2f}); fulfillment pending.",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def fulfill_settlement(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    fulfillment_reference: str,
    notes: str | None = None,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if (
                    state["negotiation_status"] != "AGREEMENT_REACHED"
                    or state["settlement_fulfillment_status"] != "PENDING"
                ):
                    raise InvalidLifecycleStateError(
                        "Settlement fulfillment can only be recorded after an approved settlement is pending fulfillment."
                    )
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET settlement_fulfillment_status = 'FULFILLED',
                        settlement_fulfillment_reference = %s,
                        settlement_fulfilled_at = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (fulfillment_reference.strip(), now, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET status = 'Ready to Close',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="SETTLEMENT_FULFILLED",
                    party="PAYER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    amount=state["settlement_amount"],
                    message=notes.strip() if notes else f"Settlement fulfilled ({fulfillment_reference.strip()}).",
                    decision="FULFILLED",
                    metadata={"fulfillment_reference": fulfillment_reference.strip()},
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Settlement fulfilled (ref: {fulfillment_reference.strip()}).",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def fail_negotiation(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    reason: str,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    py16_implemented = "PY-16" in PAYER_PREIDR_AGENT_IDS
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] not in ("OPEN", "COUNTEROFFER_PENDING"):
                    raise InvalidLifecycleStateError(
                        f"Cannot mark negotiation failed from status '{state['negotiation_status']}'."
                    )
                now = datetime.now(timezone.utc)
                selection_deadline = now + timedelta(days=IDR_SELECTION_DEADLINE_DAYS)
                next_idr_status = "READINESS_PENDING"
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = 'FAILED',
                        handoff_status = 'IDR_ASSESSMENT',
                        idr_status = %s,
                        negotiation_completed_at = %s,
                        idr_selection_started_at = %s,
                        idr_selection_deadline_at = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (next_idr_status, now, now, selection_deadline, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'IDR Management',
                        status = 'Pending IDR',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="NEGOTIATION_FAILED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=reason.strip(),
                    decision="FAILED",
                    metadata={
                        "py16_implemented": py16_implemented,
                        "py16_status": "PENDING" if py16_implemented else "NOT_IMPLEMENTED",
                    },
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Open negotiation ended without agreement; moved to IDR Management ({reason.strip()}).",
                    user_name=actor.subject,
                    timestamp=now,
                )
        detail = crm_repository.get_crm_case_detail(dispute_id, org_id)
        assert detail is not None
        detail["idrReadinessAssessment"] = {
            "agentId": "PY-16",
            "implemented": py16_implemented,
            "status": "PENDING" if py16_implemented else "NOT_IMPLEMENTED",
            "message": (
                "PY-16 IDR Readiness assessment available."
                if py16_implemented
                else "PY-16 IDR Readiness agent is not implemented in the registry; human reviewer authorization is required."
            ),
        }
        return detail
    finally:
        connection.close()


def authorize_idr(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    human_authorized: bool,
    authorization_reason: str,
) -> dict[str, Any]:
    if human_authorized is not True:
        raise InvalidLifecycleStateError(
            "Explicit human authorization confirmation is required before IDR submission."
        )
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] != "FAILED" or state["idr_status"] not in (
                    "READINESS_PENDING",
                    "READY_FOR_AUTHORIZATION",
                    "IDR_SELECTION",
                    "EOB_SUBMITTED",
                ):
                    raise InvalidLifecycleStateError(
                        f"Cannot authorize IDR from negotiation='{state['negotiation_status']}', idr='{state['idr_status']}'."
                    )
                now = datetime.now(timezone.utc)
                next_idr_status = (
                    state["idr_status"]
                    if state["idr_status"] in ("IDR_SELECTION", "EOB_SUBMITTED")
                    else "AUTHORIZED"
                )
                next_handoff_status = {
                    "IDR_SELECTION": "IDR_SELECTION",
                    "EOB_SUBMITTED": "EOB_SUBMITTED",
                }.get(next_idr_status, "IDR_AUTHORIZED")
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET idr_status = %s,
                        handoff_status = %s,
                        idr_authorized_by = %s,
                        idr_authorized_at = %s,
                        idr_authorization_reason = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        next_idr_status,
                        next_handoff_status,
                        actor.subject,
                        now,
                        authorization_reason.strip(),
                        state["case_id"],
                        tenant_uuid,
                    ),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'IDR Management',
                        status = 'IDR Authorized',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="IDR_HUMAN_AUTHORIZED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=authorization_reason.strip(),
                    decision="AUTHORIZED",
                    metadata={"human_authorized": True},
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Human reviewer authorized IDR submission: {authorization_reason.strip()}",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def submit_idr(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    confirm_human_submission: bool,
    idr_reference: str,
    submission_notes: str,
) -> dict[str, Any]:
    if confirm_human_submission is not True:
        raise InvalidLifecycleStateError(
            "IDR submission must be explicitly confirmed by an authorized human user."
        )
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["idr_status"] != "EOB_SUBMITTED" or not state["idr_authorized_by"]:
                    raise InvalidLifecycleStateError(
                        "Human IDR authorization is required, together with a selected entity and submitted EOB, before filing."
                    )
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET idr_status = 'SUBMITTED',
                        handoff_status = 'IDR_SUBMITTED',
                        idr_submitted_by = %s,
                        idr_submitted_at = %s,
                        idr_reference = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (actor.subject, now, idr_reference.strip(), state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'IDR Management',
                        status = 'Awaiting Determination',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="IDR_SUBMITTED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=submission_notes.strip(),
                    decision="SUBMITTED",
                    metadata={
                        "idr_reference": idr_reference.strip(),
                        "authorized_by": state["idr_authorized_by"],
                    },
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"IDR submitted by human reviewer (ref: {idr_reference.strip()}).",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def record_idr_outcome(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    outcome: str,
    determination_amount: Decimal,
    determination_notes: str,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["idr_status"] != "SUBMITTED":
                    raise InvalidLifecycleStateError(
                        f"IDR outcome can only be recorded after IDR submission (current status: '{state['idr_status']}')."
                    )
                now = datetime.now(timezone.utc)
                next_dispute_status = (
                    "Ready to Close"
                    if determination_amount == Decimal("0") or outcome in ("PAYER_PREVAILED", "DISMISSED")
                    else "Payment Pending"
                )
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET idr_status = 'DETERMINATION_RECORDED',
                        handoff_status = 'IDR_DETERMINATION',
                        idr_determination_outcome = %s,
                        idr_determination_amount = %s,
                        idr_determination_notes = %s,
                        idr_determination_at = %s,
                        payment_status = %s,
                        payment_amount = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        outcome,
                        determination_amount,
                        determination_notes.strip(),
                        now,
                        "NOT_APPLICABLE" if determination_amount == Decimal("0") else "PENDING",
                        determination_amount,
                        state["case_id"],
                        tenant_uuid,
                    ),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'Payment & Closure',
                        status = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (next_dispute_status, dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="IDR_OUTCOME_RECORDED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    amount=determination_amount,
                    message=determination_notes.strip(),
                    decision=outcome,
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"IDR outcome recorded ({outcome}, ${determination_amount:.2f}).",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def close_case(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    closure_notes: str,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] == "CLOSED":
                    raise InvalidLifecycleStateError("This dispute case is already closed.")

                settled_and_fulfilled = (
                    state["negotiation_status"] == "AGREEMENT_REACHED"
                    and state["settlement_fulfillment_status"] == "FULFILLED"
                )
                cursor.execute(
                    """
                    SELECT payment_status
                    FROM crm_dispute_cases
                    WHERE id = %s AND organization_id = %s
                    """,
                    (state["case_id"], tenant_uuid),
                )
                payment_row = cursor.fetchone()
                payment_status = payment_row[0] if payment_row else "NOT_APPLICABLE"
                idr_determined = (
                    state["idr_status"] == "DETERMINATION_RECORDED"
                    and payment_status in ("PROCESSED", "COMPLETED")
                )
                if not (settled_and_fulfilled or idr_determined):
                    raise InvalidLifecycleStateError(
                        "Case closure requires a fulfilled settlement or a paid IDR determination."
                    )

                now = datetime.now(timezone.utc)
                next_idr_status = "CLOSED" if idr_determined else state["idr_status"]
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = 'CLOSED',
                        idr_status = %s,
                        handoff_status = 'CLOSED',
                        closed_by = %s,
                        closed_at = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (next_idr_status, actor.subject, now, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'Payment & Closure',
                        status = 'Resolved',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="CASE_CLOSED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=closure_notes.strip(),
                    decision="CLOSED",
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Dispute case closed: {closure_notes.strip()}",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def select_idr_entity(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    idr_entity: str,
    selection_notes: str = "",
) -> dict[str, Any]:
    """Record 4-day IDR entity selection for an escalated CRM dispute case."""
    clean_entity = idr_entity.strip()
    if not clean_entity:
        raise InvalidLifecycleStateError("An IDR entity name is required.")
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] != "FAILED" or state["idr_status"] not in (
                    "READINESS_PENDING",
                    "READY_FOR_AUTHORIZATION",
                    "AUTHORIZED",
                ):
                    raise InvalidLifecycleStateError(
                        f"Cannot select IDR entity from negotiation='{state['negotiation_status']}', idr='{state['idr_status']}'."
                    )
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET idr_status = 'IDR_SELECTION',
                        handoff_status = 'IDR_SELECTION',
                        idr_selected_entity = %s,
                        idr_selected_by = %s,
                        idr_selected_at = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (clean_entity, actor.subject, now, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    INSERT INTO crm_notifications
                        (id, organization_id, case_id, dispute_id, notification_type, source, title, message, status)
                    VALUES (%s, %s, %s, %s, 'IDR_ENTITY_SELECTED', 'SYSTEM', %s, %s, 'UNREAD')
                    """,
                    (
                        uuid4(),
                        tenant_uuid,
                        state["case_id"],
                        dispute_id,
                        f"IDR Entity Selected: {clean_entity}",
                        selection_notes.strip() or f"Selected IDR entity {clean_entity}.",
                    ),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="IDR_ENTITY_SELECTED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=selection_notes.strip() or clean_entity,
                    decision="SELECTED",
                    metadata={"idr_entity": clean_entity},
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"IDR entity '{clean_entity}' selected.",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def submit_idr_eob(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    eob_document_ref: str,
    submission_notes: str = "",
) -> dict[str, Any]:
    """Associate and record EOB submission for an IDR-authorized/selected dispute."""
    clean_ref = eob_document_ref.strip()
    if not clean_ref:
        raise InvalidLifecycleStateError("An EOB document reference is required.")
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                if state["negotiation_status"] != "FAILED" or state["idr_status"] != "IDR_SELECTION":
                    raise InvalidLifecycleStateError(
                        f"EOB submission requires a recorded IDR entity selection (current idr='{state['idr_status']}')."
                    )
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET idr_status = 'EOB_SUBMITTED',
                        handoff_status = 'EOB_SUBMITTED',
                        eob_submitted_at = %s,
                        eob_submitted_by = %s,
                        eob_document_ref = %s,
                        eob_submission_status = 'SUBMITTED',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (now, actor.subject, clean_ref, state["case_id"], tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="IDR_EOB_SUBMITTED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    message=submission_notes.strip() or f"Submitted EOB {clean_ref}",
                    decision="SUBMITTED",
                    metadata={"eob_document_ref": clean_ref},
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"EOB submitted for IDR ({clean_ref}).",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def process_case_payment(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    payment_reference: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record simulated final payment & remittance for settled or IDR-determined cases."""
    clean_ref = payment_reference.strip()
    if not clean_ref:
        raise InvalidLifecycleStateError("A payment reference is required.")
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                cursor.execute(
                    """
                    SELECT payment_status, settlement_amount, idr_determination_amount
                    FROM crm_dispute_cases
                    WHERE id = %s AND organization_id = %s
                    """,
                    (state["case_id"], tenant_uuid),
                )
                row = cursor.fetchone()
                current_pay_status = row[0] if row else "NOT_APPLICABLE"
                if current_pay_status in ("PROCESSED", "COMPLETED") or (
                    state["settlement_fulfillment_status"] == "FULFILLED"
                ):
                    raise InvalidLifecycleStateError("Payment has already been processed for this case.")

                is_settled = state["negotiation_status"] == "AGREEMENT_REACHED"
                is_idr = state["idr_status"] == "DETERMINATION_RECORDED"
                if not (is_settled or is_idr):
                    raise InvalidLifecycleStateError(
                        "Payment can only be processed after settlement agreement or IDR determination."
                    )

                amount = (row[1] if is_settled else row[2]) if row else None
                now = datetime.now(timezone.utc)
                remittance_ref = f"REM-SIM-{dispute_id}"
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET payment_status = 'COMPLETED',
                        payment_reference = %s,
                        payment_amount = %s,
                        payment_processed_at = %s,
                        remittance_reference = %s,
                        settlement_fulfillment_status = CASE
                            WHEN negotiation_status = 'AGREEMENT_REACHED' THEN 'FULFILLED'
                            ELSE settlement_fulfillment_status
                        END,
                        settlement_fulfillment_reference = CASE
                            WHEN negotiation_status = 'AGREEMENT_REACHED' THEN %s
                            ELSE settlement_fulfillment_reference
                        END,
                        settlement_fulfilled_at = CASE
                            WHEN negotiation_status = 'AGREEMENT_REACHED' THEN %s
                            ELSE settlement_fulfilled_at
                        END,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (clean_ref, amount, now, remittance_ref, clean_ref, now, state["case_id"], tenant_uuid),
                )
                cursor.execute(
                    """
                    UPDATE disputes
                    SET current_stage = 'Payment & Closure',
                        status = 'Ready to Close',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (dispute_id, tenant_uuid),
                )
                _append_negotiation_event_in_cursor(
                    cursor,
                    case_id=state["case_id"],
                    organization_id=tenant_uuid,
                    dispute_id=dispute_id,
                    event_type="PAYMENT_PROCESSED",
                    party="REVIEWER",
                    actor_subject=actor.subject,
                    actor_role=actor.role.value,
                    amount=amount,
                    message=notes.strip() or f"Simulated payment processed ({clean_ref}).",
                    decision="COMPLETED",
                    metadata={"payment_reference": clean_ref, "remittance_reference": remittance_ref},
                )
                _append_dispute_audit_in_cursor(
                    cursor,
                    dispute_id=dispute_id,
                    action=f"Simulated payment processed ({clean_ref}, remittance {remittance_ref}).",
                    user_name=actor.subject,
                    timestamp=now,
                )
        return crm_repository.get_crm_case_detail(dispute_id, org_id)  # type: ignore[return-value]
    finally:
        connection.close()


def list_notifications(
    organization_id: str,
    *,
    status_filter: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    tenant_uuid = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            if status_filter:
                cursor.execute(
                    """
                    SELECT id, dispute_id, notification_type, source, title, message, status,
                           acknowledged_by, acknowledged_at, created_at
                    FROM crm_notifications
                    WHERE organization_id = %s AND status = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (tenant_uuid, status_filter, limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, dispute_id, notification_type, source, title, message, status,
                           acknowledged_by, acknowledged_at, created_at
                    FROM crm_notifications
                    WHERE organization_id = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (tenant_uuid, limit),
                )
            return [
                {
                    "id": str(r[0]),
                    "disputeId": r[1],
                    "notificationType": r[2],
                    "source": r[3],
                    "title": r[4],
                    "message": r[5],
                    "status": r[6],
                    "acknowledgedBy": r[7],
                    "acknowledgedAt": r[8].isoformat() if r[8] else None,
                    "createdAt": r[9].isoformat() if r[9] else None,
                }
                for r in cursor.fetchall()
            ]
    finally:
        connection.close()


def create_notification(
    dispute_id: str,
    actor: AuthenticatedActor,
    *,
    notification_type: str,
    source: str,
    title: str,
    message: str,
) -> dict[str, Any]:
    org_id = str(actor.organization_id)
    tenant_uuid = actor.organization_id
    notif_id = uuid4()
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                state = _ensure_case_row_in_cursor(cursor, dispute_id, org_id, actor)
                cursor.execute(
                    """
                    INSERT INTO crm_notifications
                        (id, organization_id, case_id, dispute_id, notification_type, source, title, message, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'UNREAD')
                    RETURNING created_at
                    """,
                    (
                        notif_id,
                        tenant_uuid,
                        state["case_id"],
                        dispute_id,
                        notification_type.strip(),
                        source.strip(),
                        title.strip(),
                        message.strip(),
                    ),
                )
                created_at = cursor.fetchone()[0]
        return {
            "id": str(notif_id),
            "disputeId": dispute_id,
            "notificationType": notification_type.strip(),
            "source": source.strip(),
            "title": title.strip(),
            "message": message.strip(),
            "status": "UNREAD",
            "acknowledgedBy": None,
            "acknowledgedAt": None,
            "createdAt": created_at.isoformat() if created_at else None,
        }
    finally:
        connection.close()


def acknowledge_notification(notification_id: str, actor: AuthenticatedActor) -> dict[str, Any]:
    notif_uuid = UUID(notification_id)
    tenant_uuid = actor.organization_id
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_notifications
                    SET status = 'ACKNOWLEDGED',
                        acknowledged_by = %s,
                        acknowledged_at = %s
                    WHERE id = %s AND organization_id = %s
                    RETURNING id, dispute_id, notification_type, source, title, message, status,
                              acknowledged_by, acknowledged_at, created_at
                    """,
                    (actor.subject, now, notif_uuid, tenant_uuid),
                )
                r = cursor.fetchone()
                if r is None:
                    raise CaseNotFoundError("Notification was not found.")
                return {
                    "id": str(r[0]),
                    "disputeId": r[1],
                    "notificationType": r[2],
                    "source": r[3],
                    "title": r[4],
                    "message": r[5],
                    "status": r[6],
                    "acknowledgedBy": r[7],
                    "acknowledgedAt": r[8].isoformat() if r[8] else None,
                    "createdAt": r[9].isoformat() if r[9] else None,
                }
    finally:
        connection.close()


def evaluate_deadlines(
    organization_id: str,
    *,
    now_override: datetime | None = None,
) -> dict[str, int]:
    """Evaluate 30-day negotiation & 4-day IDR selection deadlines and emit idempotent notifications."""
    tenant_uuid = UUID(organization_id)
    now = now_override or datetime.now(timezone.utc)
    warning_cutoff = now + timedelta(days=DEADLINE_WARNING_DAYS)
    checked = 0
    approaching = 0
    expired = 0
    created = 0

    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, dispute_id, negotiation_status, negotiation_deadline_at,
                           idr_status, idr_selection_deadline_at
                    FROM crm_dispute_cases
                    WHERE organization_id = %s AND handed_over = TRUE AND negotiation_status != 'CLOSED'
                    """,
                    (tenant_uuid,),
                )
                for case_id, dispute_id, neg_status, neg_dl, idr_status, sel_dl in cursor.fetchall():
                    checked += 1
                    checks = []
                    if neg_status in ("OPEN", "COUNTEROFFER_PENDING") and neg_dl is not None:
                        checks.append(("NEGOTIATION_DEADLINE", neg_dl, "30-day negotiation"))
                    if neg_status == "FAILED" and idr_status in ("READINESS_PENDING", "READY_FOR_AUTHORIZATION", "AUTHORIZED") and sel_dl is not None:
                        checks.append(("IDR_SELECTION_DEADLINE", sel_dl, "4-day IDR selection"))

                    for kind, dl, label in checks:
                        if dl <= now:
                            expired += 1
                            notif_type = f"{kind}_EXPIRED"
                            title = f"{label.title()} Deadline Expired"
                            msg = f"Dispute {dispute_id} exceeded the {label} deadline ({dl.date().isoformat()})."
                        elif dl <= warning_cutoff:
                            approaching += 1
                            notif_type = f"{kind}_APPROACHING"
                            title = f"{label.title()} Deadline Approaching"
                            msg = f"Dispute {dispute_id} {label} deadline is due on {dl.date().isoformat()}."
                        else:
                            continue

                        cursor.execute(
                            """
                            SELECT 1 FROM crm_notifications
                            WHERE organization_id = %s AND dispute_id = %s AND notification_type = %s
                            LIMIT 1
                            """,
                            (tenant_uuid, dispute_id, notif_type),
                        )
                        if cursor.fetchone() is None:
                            cursor.execute(
                                """
                                INSERT INTO crm_notifications
                                    (id, organization_id, case_id, dispute_id, notification_type, source, title, message, status)
                                VALUES (%s, %s, %s, %s, %s, 'DEADLINE_SCHEDULER', %s, %s, 'UNREAD')
                                """,
                                (uuid4(), tenant_uuid, case_id, dispute_id, notif_type, title, msg),
                            )
                            created += 1
        return {
            "checked": checked,
            "approaching": approaching,
            "expired": expired,
            "notifications_created": created,
        }
    finally:
        connection.close()
