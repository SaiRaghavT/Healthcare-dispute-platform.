"""Human-controlled negotiation, settlement, and IDR lifecycle for Payer CRM."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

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
        or idr_status == "DETERMINATION_RECORDED"
    ) and can_review:
        actions.append("CLOSE_CASE")

    if neg_status == "FAILED" and idr_status in ("READINESS_PENDING", "READY_FOR_AUTHORIZATION") and can_review:
        actions.append("AUTHORIZE_IDR")

    if idr_status == "AUTHORIZED" and can_review:
        actions.append("SUBMIT_IDR")

    if idr_status == "SUBMITTED" and can_review:
        actions.append("RECORD_IDR_OUTCOME")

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
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = 'OPEN',
                        handoff_status = 'OPEN_NEGOTIATION',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (state["case_id"], tenant_uuid),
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
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        settlement_amount,
                        settlement_terms.strip(),
                        actor.subject,
                        now,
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
                next_idr_status = "READINESS_PENDING"
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET negotiation_status = 'FAILED',
                        handoff_status = 'IDR_ASSESSMENT',
                        idr_status = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (next_idr_status, state["case_id"], tenant_uuid),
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
                ):
                    raise InvalidLifecycleStateError(
                        f"Cannot authorize IDR from negotiation='{state['negotiation_status']}', idr='{state['idr_status']}'."
                    )
                now = datetime.now(timezone.utc)
                cursor.execute(
                    """
                    UPDATE crm_dispute_cases
                    SET idr_status = 'AUTHORIZED',
                        handoff_status = 'IDR_AUTHORIZED',
                        idr_authorized_by = %s,
                        idr_authorized_at = %s,
                        idr_authorization_reason = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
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
                if state["idr_status"] != "AUTHORIZED" or not state["idr_authorized_by"]:
                    raise InvalidLifecycleStateError(
                        "Human IDR authorization is required before submitting an IDR case."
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
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        outcome,
                        determination_amount,
                        determination_notes.strip(),
                        now,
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
                idr_determined = state["idr_status"] == "DETERMINATION_RECORDED"
                if not (settled_and_fulfilled or idr_determined):
                    raise InvalidLifecycleStateError(
                        "Case closure requires either a fulfilled settlement or a recorded IDR determination."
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
