"""Tenant-scoped PostgreSQL persistence for Pre-IDR -> CRM handoffs and negotiation."""

from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from typing import Any
from uuid import UUID, uuid4

from psycopg2.extras import Json

from backend.app.core.database import get_db_connection
from backend.app.core.workflow_crypto import (
    decrypt_workflow_value,
    encrypt_workflow_value,
)
from backend.app.modules.payer_crm.schemas import PreIdrCrmHandoff
from backend.app.modules.payer_crm.services.handoff_service import (
    build_agent_catalog,
    build_handoff_payload,
    derive_handoff_status,
)
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
    json_dumps_with_decimals,
    restore_financial_json_values,
)


class CaseNotFoundError(LookupError):
    """Raised when a CRM dispute case does not exist in the caller's tenant."""


class InvalidLifecycleStateError(ValueError):
    """Raised when a negotiation, settlement, or IDR transition is invalid."""


def _seal_handoff(handoff: PreIdrCrmHandoff) -> bytes:
    payload = json_dumps_with_decimals(
        handoff.model_dump(mode="python"),
        separators=(",", ":"),
    ).encode("utf-8")
    return encrypt_workflow_value(payload)


def _open_handoff(blob: bytes) -> dict[str, Any]:
    raw = restore_financial_json_values(
        json.loads(decrypt_workflow_value(bytes(blob)).decode("utf-8"))
    )
    return decimal_safe_json_value(raw)


def _money(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return format(value, ".2f")
    return format(Decimal(str(value)), ".2f")


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _lookup_payer_name(cursor, organization_id: UUID) -> str:
    cursor.execute(
        "SELECT name FROM organizations WHERE id = %s",
        (organization_id,),
    )
    row = cursor.fetchone()
    if isinstance(row, tuple) and row and row[0]:
        return str(row[0])
    return "Payer Organization"


def _append_negotiation_event_in_cursor(
    cursor,
    *,
    case_id: UUID,
    organization_id: UUID,
    dispute_id: str,
    event_type: str,
    party: str,
    actor_subject: str,
    actor_role: str,
    amount: Decimal | None = None,
    message: str | None = None,
    decision: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    event_id = uuid4()
    now = datetime.now(timezone.utc)
    clean_meta = decimal_safe_json_value(dict(metadata or {}))
    cursor.execute(
        """
        INSERT INTO crm_negotiation_events (
            id, case_id, organization_id, dispute_id, event_type,
            party, amount, message, decision, metadata,
            actor_subject, actor_role, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            event_id,
            case_id,
            organization_id,
            dispute_id,
            event_type,
            party,
            amount,
            message,
            decision,
            Json(clean_meta, dumps=json_dumps_with_decimals),
            actor_subject,
            actor_role,
            now,
        ),
    )
    return {
        "id": str(event_id),
        "case_id": str(case_id),
        "dispute_id": dispute_id,
        "event_type": event_type,
        "party": party,
        "amount": _money(amount),
        "message": message,
        "decision": decision,
        "metadata": clean_meta,
        "actor_subject": actor_subject,
        "actor_role": actor_role,
        "created_at": now.isoformat(),
    }


def _append_dispute_audit_in_cursor(
    cursor,
    *,
    dispute_id: str,
    action: str,
    user_name: str,
    timestamp: datetime | None = None,
) -> None:
    now = timestamp or datetime.now(timezone.utc)
    cursor.execute(
        """
        INSERT INTO dispute_audit_history (
            dispute_id, event_date, event_timestamp, action, user_name
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        (dispute_id, now.date(), now, action, user_name),
    )


import threading

_HANDOVER_SCHEMA_LOCK = threading.Lock()
_HANDOVER_SCHEMA_ENSURED = False


def _ensure_handover_columns(cursor) -> None:
    global _HANDOVER_SCHEMA_ENSURED
    if _HANDOVER_SCHEMA_ENSURED:
        return
    with _HANDOVER_SCHEMA_LOCK:
        if _HANDOVER_SCHEMA_ENSURED:
            return
        cursor.execute(
            """
            ALTER TABLE crm_dispute_cases
                ADD COLUMN IF NOT EXISTS handed_over BOOLEAN NOT NULL DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS handed_over_at TIMESTAMPTZ,
                ADD COLUMN IF NOT EXISTS handed_over_by TEXT
            """
        )
        _HANDOVER_SCHEMA_ENSURED = True


def upsert_case_in_cursor(
    cursor,
    *,
    dispute: Mapping[str, Any],
    organization_id: str,
    source_event: str,
    workflow_execution_id: str | None = None,
    claim_record_id: str | None = None,
    workflow_state: Mapping[str, Any] | None = None,
    agent_status: Mapping[str, str] | None = None,
    workflow_status: str | None = None,
    business_status: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    trace_id: str | None = None,
    actor_subject: str | None = None,
    idempotency_key: str | None = None,
) -> str:
    """Idempotently create or update the CRM case for a PY-01 dispute."""
    _ensure_handover_columns(cursor)
    tenant_uuid = UUID(organization_id)
    dispute_id = str(dispute["id"])
    payer_name = _lookup_payer_name(cursor, tenant_uuid)

    cursor.execute(
        """
        SELECT id, handoff_status, workflow_execution_id, claim_record_id,
               handoff_created_at, last_handoff_idempotency_key
        FROM crm_dispute_cases
        WHERE dispute_id = %s AND organization_id = %s
        FOR UPDATE
        """,
        (dispute_id, tenant_uuid),
    )
    existing = cursor.fetchone()
    if not isinstance(existing, tuple):
        existing = None

    case_id = existing[0] if existing and isinstance(existing[0], UUID) else uuid4()
    existing_handoff_status = existing[1] if existing and isinstance(existing[1], str) else None
    resolved_workflow_id = workflow_execution_id or (
        str(existing[2]) if existing and existing[2] else None
    )
    claim_nested = dispute.get("claim")
    inferred_claim_record_id = claim_record_id or (
        str(claim_nested.get("claimRecordId"))
        if isinstance(claim_nested, Mapping) and claim_nested.get("claimRecordId")
        else None
    ) or (str(existing[3]) if existing and existing[3] else None)

    created_at_iso = (
        existing[4].isoformat()
        if existing and isinstance(existing[4], (date, datetime))
        else datetime.now(timezone.utc).isoformat()
    )
    updated_at_iso = datetime.now(timezone.utc).isoformat()

    handoff = build_handoff_payload(
        handoff_id=str(case_id),
        dispute=dispute,
        organization_id=organization_id,
        payer_name=payer_name,
        source_event=source_event,
        workflow_execution_id=resolved_workflow_id,
        claim_record_id=inferred_claim_record_id,
        workflow_state=workflow_state,
        agent_status=agent_status,
        workflow_status=workflow_status,
        business_status=business_status,
        errors=errors,
        trace_id=trace_id,
        actor_subject=actor_subject,
        created_at=created_at_iso,
        updated_at=updated_at_iso,
    )
    next_handoff_status = derive_handoff_status(
        workflow_execution_id=resolved_workflow_id,
        workflow_status=handoff.workflow_status,
        existing_handoff_status=existing_handoff_status,
    )
    sealed_handoff = _seal_handoff(handoff)
    is_explicit_handover = source_event == "MANUAL_SYNC"
    handed_over_at_val = datetime.now(timezone.utc) if is_explicit_handover else None
    handed_over_by_val = actor_subject if is_explicit_handover else None

    cursor.execute(
        """
        INSERT INTO crm_dispute_cases (
            id, organization_id, dispute_id, claim_record_id,
            claim_number, provider_name, payer_name, workflow_execution_id,
            handoff_schema_version, handoff_status, handoff_payload,
            source_event, last_handoff_idempotency_key, py_agent_status,
            handed_over, handed_over_at, handed_over_by,
            handoff_created_at, handoff_updated_at
        )
        VALUES (
            %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s,
            CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        )
        ON CONFLICT (dispute_id) DO UPDATE SET
            claim_record_id = COALESCE(EXCLUDED.claim_record_id, crm_dispute_cases.claim_record_id),
            claim_number = COALESCE(EXCLUDED.claim_number, crm_dispute_cases.claim_number),
            provider_name = COALESCE(EXCLUDED.provider_name, crm_dispute_cases.provider_name),
            payer_name = EXCLUDED.payer_name,
            workflow_execution_id = COALESCE(EXCLUDED.workflow_execution_id, crm_dispute_cases.workflow_execution_id),
            handoff_schema_version = EXCLUDED.handoff_schema_version,
            handoff_status = EXCLUDED.handoff_status,
            handoff_payload = EXCLUDED.handoff_payload,
            source_event = EXCLUDED.source_event,
            last_handoff_idempotency_key = COALESCE(EXCLUDED.last_handoff_idempotency_key, crm_dispute_cases.last_handoff_idempotency_key),
            py_agent_status = EXCLUDED.py_agent_status,
            handed_over = crm_dispute_cases.handed_over OR EXCLUDED.handed_over,
            handed_over_at = COALESCE(crm_dispute_cases.handed_over_at, EXCLUDED.handed_over_at),
            handed_over_by = COALESCE(crm_dispute_cases.handed_over_by, EXCLUDED.handed_over_by),
            handoff_updated_at = CURRENT_TIMESTAMP,
            updated_at = CURRENT_TIMESTAMP
        WHERE crm_dispute_cases.organization_id = EXCLUDED.organization_id
        """,
        (
            case_id,
            tenant_uuid,
            dispute_id,
            UUID(inferred_claim_record_id) if inferred_claim_record_id else None,
            handoff.claim_id,
            handoff.provider,
            payer_name,
            UUID(resolved_workflow_id) if resolved_workflow_id else None,
            handoff.schema_version,
            next_handoff_status,
            sealed_handoff,
            source_event,
            idempotency_key,
            Json(handoff.agent_status),
            is_explicit_handover,
            handed_over_at_val,
            handed_over_by_val,
        ),
    )
    if existing is None or source_event in ("WORKFLOW_FINALIZE", "MANUAL_SYNC"):
        should_log = True
        if (
            existing is not None
            and idempotency_key
            and existing[5] == idempotency_key
        ):
            should_log = False
        if should_log:
            _append_negotiation_event_in_cursor(
                cursor,
                case_id=case_id,
                organization_id=tenant_uuid,
                dispute_id=dispute_id,
                event_type="HANDOFF_SYNCED",
                party="SYSTEM",
                actor_subject=actor_subject or "SYSTEM",
                actor_role="SYSTEM",
                message=f"Pre-IDR handoff synchronized ({source_event}; workflow status: {handoff.workflow_status}).",
                decision=next_handoff_status,
                metadata={
                    "schema_version": handoff.schema_version,
                    "source_event": source_event,
                    "workflow_execution_id": resolved_workflow_id,
                    "registered_agents": list(PAYER_PREIDR_AGENT_IDS),
                },
            )
    return str(case_id)


def link_workflow_in_cursor(
    cursor,
    *,
    claim_record_id: str,
    organization_id: str,
    workflow_execution_id: str,
) -> None:
    cursor.execute(
        """
        UPDATE crm_dispute_cases
        SET workflow_execution_id = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE claim_record_id = %s AND organization_id = %s
        """,
        (UUID(workflow_execution_id), UUID(claim_record_id), UUID(organization_id)),
    )


def _load_dispute_row(cursor, dispute_id: str, organization_id: UUID):
    cursor.execute(
        """
        SELECT d.id, d.claim_id, d.provider, d.member, d.service_date,
               d.received_date, d.deadline, d.assigned_user, d.amount,
               d.billed_amount, d.allowed_amount, d.paid_amount,
               d.adjustments, d.member_responsibility, d.reason,
               d.current_stage, d.status, d.priority, d.claim_type,
               d.place_of_service, d.claim_review_complete, d.claim,
               d.workflow_execution_id, d.claim_record_id, d.created_at,
               d.updated_at, o.name
        FROM disputes AS d
        JOIN organizations AS o ON o.id = d.organization_id
        WHERE d.id = %s AND d.organization_id = %s
        """,
        (dispute_id, organization_id),
    )
    return cursor.fetchone()


def _dispute_dict_from_row(row) -> dict[str, Any]:
    claim_json = restore_financial_json_values(row[21] or {})
    if isinstance(claim_json, dict) and "_idempotency" in claim_json:
        claim_json = {k: v for k, v in claim_json.items() if k != "_idempotency"}
    return {
        "id": row[0],
        "claimId": row[1] or "",
        "provider": row[2] or "",
        "member": row[3] or "",
        "serviceDate": _iso(row[4]) or "",
        "receivedDate": _iso(row[5]) or "",
        "deadline": _iso(row[6]) or "",
        "assignedUser": row[7] or "",
        "amount": _money(row[8]),
        "billedAmount": _money(row[9]),
        "allowedAmount": _money(row[10]),
        "paidAmount": _money(row[11]),
        "adjustments": _money(row[12]),
        "memberResponsibility": _money(row[13]),
        "reason": row[14] or "",
        "currentStage": row[15],
        "status": row[16],
        "priority": row[17] or "",
        "claimType": row[18] or "",
        "pos": row[19] or "",
        "claimReviewComplete": bool(row[20]),
        "claim": decimal_safe_json_value(claim_json),
        "workflowExecutionId": str(row[22]) if row[22] else None,
        "claimRecordId": str(row[23]) if row[23] else None,
        "createdAt": _iso(row[24]),
        "updatedAt": _iso(row[25]),
    }


def _load_workflow_bundle(cursor, dispute_id: str, workflow_execution_id: UUID | None, organization_id: UUID):
    if workflow_execution_id is not None:
        cursor.execute(
            """
            SELECT id, overall_status, agent_status, error_details,
                   workflow_state, trace_id, started_at, completed_at
            FROM workflow_executions
            WHERE id = %s AND organization_id = %s
            """,
            (workflow_execution_id, organization_id),
        )
    else:
        cursor.execute(
            """
            SELECT id, overall_status, agent_status, error_details,
                   workflow_state, trace_id, started_at, completed_at
            FROM workflow_executions
            WHERE dispute_id = %s AND organization_id = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (dispute_id, organization_id),
        )
    row = cursor.fetchone()
    if row is None:
        return None
    wf_state = restore_financial_json_values(
        json.loads(decrypt_workflow_value(bytes(row[4])).decode("utf-8"))
    )
    return {
        "workflow_id": str(row[0]),
        "overall_status": row[1],
        "agent_status": row[2] or {},
        "errors": row[3] or [],
        "workflow_state": wf_state if isinstance(wf_state, dict) else {},
        "trace_id": row[5],
        "started_at": _iso(row[6]),
        "completed_at": _iso(row[7]),
    }


def sync_case_handoff(
    dispute_id: str,
    organization_id: str,
    *,
    actor_subject: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Idempotently sync a dispute and its PY workflow outputs into CRM."""
    tenant_uuid = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                dispute_row = _load_dispute_row(cursor, dispute_id, tenant_uuid)
                if dispute_row is None:
                    raise CaseNotFoundError("Dispute was not found.")
                dispute = _dispute_dict_from_row(dispute_row)
                wf_bundle = _load_workflow_bundle(
                    cursor, dispute_id, dispute_row[22], tenant_uuid
                )
                if wf_bundle is not None:
                    if wf_bundle.get("overall_status") not in ("COMPLETED", "PARTIAL_ASSESSMENT"):
                        raise InvalidLifecycleStateError(
                            "Pre-IDR assessment must be COMPLETED before handover to CRM."
                        )
                    wf_state = wf_bundle.get("workflow_state") or {}
                    evidence = wf_state.get("evidence_readiness_result") or {}
                    if evidence.get("readiness_status") in (
                        "NOT_READY",
                        "INCOMPLETE",
                        "MISSING_EVIDENCE",
                    ):
                        missing = (
                            evidence.get("missing_documents")
                            or evidence.get("missing_items")
                            or ["Required supporting evidence is incomplete"]
                        )
                        raise InvalidLifecycleStateError(
                            f"Handover blocked: incomplete evidence ({', '.join(map(str, missing))})."
                        )
                    eligibility = wf_state.get("eligibility_pathway_result") or {}
                    if eligibility.get("status") == "NOT_ELIGIBLE":
                        raise InvalidLifecycleStateError(
                            "Handover blocked: dispute is not eligible for IDR/CRM escalation."
                        )
                upsert_case_in_cursor(
                    cursor,
                    dispute=dispute,
                    organization_id=organization_id,
                    source_event="MANUAL_SYNC",
                    workflow_execution_id=wf_bundle["workflow_id"] if wf_bundle else None,
                    claim_record_id=dispute["claimRecordId"],
                    workflow_state=wf_bundle["workflow_state"] if wf_bundle else None,
                    agent_status=wf_bundle["agent_status"] if wf_bundle else None,
                    workflow_status=wf_bundle["overall_status"] if wf_bundle else "REGISTERED",
                    errors=wf_bundle["errors"] if wf_bundle else [],
                    trace_id=wf_bundle["trace_id"] if wf_bundle else None,
                    actor_subject=actor_subject,
                    idempotency_key=idempotency_key,
                )
        detail = get_crm_case_detail(dispute_id, organization_id)
        if detail is None:
            raise CaseNotFoundError("Dispute was not found.")
        return detail
    finally:
        connection.close()


def list_crm_cases(
    organization_id: str,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("CRM case page size must be between 1 and 200.")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("CRM case offset must be non-negative.")

    tenant_uuid = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_handover_columns(cursor)
            cursor.execute(
                """
                SELECT d.id, d.claim_id, d.provider, d.member, d.service_date,
                       d.received_date, d.deadline, d.assigned_user, d.amount,
                       d.billed_amount, d.allowed_amount, d.paid_amount,
                       d.reason, d.current_stage, d.status, d.priority,
                       d.claim_type, d.claim_record_id,
                       COALESCE(c.workflow_execution_id, d.workflow_execution_id, w.id) AS wf_id,
                       o.name AS payer_name,
                       c.id AS case_id,
                       COALESCE(c.handoff_schema_version, '1.0.0') AS schema_version,
                       COALESCE(c.handoff_status, CASE WHEN w.overall_status = 'COMPLETED' THEN 'ASSESSMENT_COMPLETE' ELSE 'REGISTERED' END) AS handoff_status,
                       COALESCE(c.negotiation_status, 'NOT_STARTED') AS negotiation_status,
                       COALESCE(c.idr_status, 'NOT_REQUIRED') AS idr_status,
                       c.settlement_amount,
                       COALESCE(c.settlement_fulfillment_status, 'NOT_APPLICABLE') AS fulfillment_status,
                       COALESCE(c.py_agent_status, w.agent_status, '{}'::jsonb) AS py_agent_status,
                       w.overall_status AS workflow_status,
                       COALESCE(c.handoff_updated_at, d.updated_at) AS handoff_updated_at,
                       c.negotiation_started_at,
                       c.negotiation_deadline_at,
                       c.negotiation_completed_at,
                       c.idr_selection_started_at,
                       c.idr_selection_deadline_at,
                       c.idr_selected_entity,
                       c.idr_selected_at,
                       c.eob_submitted_at,
                       c.eob_document_ref,
                       c.eob_submission_status,
                       c.payment_status,
                       c.payment_reference,
                       c.payment_amount,
                       c.payment_processed_at,
                       c.remittance_reference,
                       last_payer_offer.amount,
                       last_provider_offer.amount
                FROM disputes AS d
                JOIN organizations AS o ON o.id = d.organization_id
                LEFT JOIN crm_dispute_cases AS c
                  ON c.dispute_id = d.id AND c.organization_id = d.organization_id
                LEFT JOIN LATERAL (
                    SELECT event.amount
                    FROM crm_negotiation_events AS event
                    WHERE event.case_id = c.id
                      AND event.organization_id = c.organization_id
                      AND event.party = 'PAYER'
                      AND event.event_type IN ('OFFER', 'COUNTEROFFER')
                    ORDER BY event.created_at DESC, event.id DESC
                    LIMIT 1
                ) AS last_payer_offer ON TRUE
                LEFT JOIN LATERAL (
                    SELECT event.amount
                    FROM crm_negotiation_events AS event
                    WHERE event.case_id = c.id
                      AND event.organization_id = c.organization_id
                      AND event.party = 'PROVIDER'
                      AND event.event_type IN ('OFFER', 'COUNTEROFFER')
                    ORDER BY event.created_at DESC, event.id DESC
                    LIMIT 1
                ) AS last_provider_offer ON TRUE
                LEFT JOIN LATERAL (
                    SELECT execution.id, execution.overall_status, execution.agent_status
                    FROM workflow_executions AS execution
                    WHERE execution.organization_id = d.organization_id
                      AND (execution.id = COALESCE(c.workflow_execution_id, d.workflow_execution_id) OR execution.dispute_id = d.id)
                    ORDER BY CASE WHEN execution.id = COALESCE(c.workflow_execution_id, d.workflow_execution_id) THEN 0 ELSE 1 END,
                             execution.created_at DESC
                    LIMIT 1
                ) AS w ON TRUE
                WHERE d.organization_id = %s
                  AND COALESCE(c.handed_over, FALSE) = TRUE
                ORDER BY COALESCE(c.updated_at, d.updated_at) DESC, d.id
                LIMIT %s OFFSET %s
                """,
                (tenant_uuid, limit, offset),
            )
            rows = cursor.fetchall()

        return [
            {
                "caseId": str(row[20]) if row[20] else None,
                "disputeId": row[0],
                "handedOverToCrm": True,
                "claimId": row[1] or "",
                "provider": row[2] or "",
                "member": row[3] or "",
                "payer": row[19],
                "organizationId": organization_id,
                "serviceDate": _iso(row[4]),
                "receivedDate": _iso(row[5]),
                "deadline": _iso(row[6]),
                "assignedUser": row[7] or "",
                "amount": _money(row[8]),
                "billedAmount": _money(row[9]),
                "allowedAmount": _money(row[10]),
                "paidAmount": _money(row[11]),
                "reason": row[12] or "",
                "currentStage": row[13],
                "status": row[14],
                "priority": row[15] or "",
                "claimType": row[16] or "",
                "claimRecordId": str(row[17]) if row[17] else None,
                "workflowId": str(row[18]) if row[18] else None,
                "handoffSchemaVersion": row[21],
                "handoffStatus": row[22],
                "negotiationStatus": row[23],
                "idrStatus": row[24],
                "settlementAmount": _money(row[25]),
                "settlementFulfillmentStatus": row[26],
                "pyAgentStatus": row[27] or {},
                "workflowStatus": row[28],
                "handoffUpdatedAt": _iso(row[29]),
                "negotiationStartedAt": _iso(row[30]),
                "negotiationDeadlineAt": _iso(row[31]),
                "negotiationCompletedAt": _iso(row[32]),
                "idrSelectionStartedAt": _iso(row[33]),
                "idrSelectionDeadlineAt": _iso(row[34]),
                "idrSelectedEntity": row[35],
                "idrSelectedAt": _iso(row[36]),
                "eobSubmittedAt": _iso(row[37]),
                "eobDocumentRef": row[38],
                "eobSubmissionStatus": row[39] or "NOT_SUBMITTED",
                "paymentStatus": row[40] or "NOT_APPLICABLE",
                "paymentReference": row[41],
                "paymentAmount": _money(row[42]),
                "paymentProcessedAt": _iso(row[43]),
                "remittanceReference": row[44],
                "lastPayerOffer": _money(row[45]),
                "lastProviderOffer": _money(row[46]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_handed_over_dispute_ids(organization_id: str) -> set[str]:
    tenant_uuid = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_handover_columns(cursor)
            cursor.execute(
                """
                SELECT dispute_id
                FROM crm_dispute_cases
                WHERE organization_id = %s AND handed_over = TRUE
                """,
                (tenant_uuid,),
            )
            return {str(row[0]) for row in cursor.fetchall()}
    finally:
        connection.close()


def get_crm_case_detail(
    dispute_id: str,
    organization_id: str,
) -> dict[str, Any] | None:
    tenant_uuid = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            _ensure_handover_columns(cursor)
            dispute_row = _load_dispute_row(cursor, dispute_id, tenant_uuid)
            if dispute_row is None:
                return None

            dispute = _dispute_dict_from_row(dispute_row)
            payer_name = str(dispute_row[26])

            cursor.execute(
                """
                SELECT id, handoff_schema_version, handoff_status, handoff_payload,
                       source_event, py_agent_status, negotiation_status, idr_status,
                       settlement_amount, settlement_terms, settlement_approved_by,
                       settlement_approved_at, settlement_fulfillment_status,
                       settlement_fulfillment_reference, settlement_fulfilled_at,
                       idr_authorized_by, idr_authorized_at, idr_authorization_reason,
                       idr_submitted_by, idr_submitted_at, idr_reference,
                       idr_determination_outcome, idr_determination_amount,
                       idr_determination_notes, idr_determination_at,
                       closed_by, closed_at, handoff_created_at, handoff_updated_at,
                       workflow_execution_id, claim_record_id, handed_over,
                       negotiation_started_at, negotiation_deadline_at,
                       negotiation_completed_at, idr_selection_started_at,
                       idr_selection_deadline_at, idr_selected_entity,
                       idr_selected_by, idr_selected_at, eob_submitted_at,
                       eob_submitted_by, eob_document_ref, eob_submission_status,
                       payment_status, payment_reference, payment_amount,
                       payment_processed_at, remittance_reference
                FROM crm_dispute_cases
                WHERE dispute_id = %s AND organization_id = %s AND handed_over = TRUE
                """,
                (dispute_id, tenant_uuid),
            )
            case_row = cursor.fetchone()
            if case_row is None:
                return None

            resolved_wf_uuid = (
                case_row[29] if case_row and case_row[29] else dispute_row[22]
            )
            wf_bundle = _load_workflow_bundle(
                cursor, dispute_id, resolved_wf_uuid, tenant_uuid
            )

            resolved_claim_uuid = (
                case_row[30] if case_row and case_row[30] else dispute_row[23]
            )
            linked_claim = None
            if resolved_claim_uuid is not None:
                cursor.execute(
                    """
                    SELECT c.id, c.claim_number, c.provider_name, c.provider_npi,
                           c.member_id, c.service_date, c.claim_type, c.status,
                           c.total_billed, a.total_allowed, a.member_responsibility,
                           a.payer_amount, p.simulation_reference, p.amount, p.status,
                           r.id
                    FROM claims AS c
                    LEFT JOIN claim_adjudications AS a
                      ON a.claim_id = c.id AND a.organization_id = c.organization_id
                    LEFT JOIN simulated_claim_payments AS p
                      ON p.claim_id = c.id AND p.organization_id = c.organization_id
                    LEFT JOIN claim_remittances AS r
                      ON r.claim_id = c.id AND r.organization_id = c.organization_id
                    WHERE c.id = %s AND c.organization_id = %s
                    """,
                    (resolved_claim_uuid, tenant_uuid),
                )
                claim_row = cursor.fetchone()
                if claim_row is not None:
                    linked_claim = {
                        "claimRecordId": str(claim_row[0]),
                        "claimNumber": claim_row[1],
                        "providerName": claim_row[2],
                        "providerNpi": claim_row[3],
                        "memberId": claim_row[4],
                        "serviceDate": _iso(claim_row[5]),
                        "claimType": claim_row[6],
                        "status": claim_row[7],
                        "totalBilled": _money(claim_row[8]),
                        "totalAllowed": _money(claim_row[9]),
                        "memberResponsibility": _money(claim_row[10]),
                        "payerAmount": _money(claim_row[11]),
                        "paymentReference": claim_row[12],
                        "paymentAmount": _money(claim_row[13]),
                        "paymentStatus": claim_row[14],
                        "remittanceId": str(claim_row[15]) if claim_row[15] else None,
                    }

            cursor.execute(
                """
                SELECT event_date, event_timestamp, action, user_name
                FROM dispute_audit_history
                WHERE dispute_id = %s
                ORDER BY event_timestamp ASC, id ASC
                """,
                (dispute_id,),
            )
            audit_history = [
                {
                    "date": _iso(ev[0]),
                    "timestamp": _iso(ev[1]),
                    "action": ev[2],
                    "user": ev[3],
                }
                for ev in cursor.fetchall()
            ]
            dispute["auditHistory"] = audit_history

            negotiation_events: list[dict[str, Any]] = []
            if case_row is not None:
                cursor.execute(
                    """
                    SELECT id, case_id, dispute_id, event_type, party, amount,
                           message, decision, metadata, actor_subject, actor_role, created_at
                    FROM crm_negotiation_events
                    WHERE case_id = %s AND organization_id = %s
                    ORDER BY created_at ASC, id ASC
                    """,
                    (case_row[0], tenant_uuid),
                )
                negotiation_events = [
                    {
                        "id": str(ev[0]),
                        "case_id": str(ev[1]),
                        "dispute_id": ev[2],
                        "event_type": ev[3],
                        "party": ev[4],
                        "amount": _money(ev[5]),
                        "message": ev[6],
                        "decision": ev[7],
                        "metadata": decimal_safe_json_value(ev[8] or {}),
                        "actor_subject": ev[9],
                        "actor_role": ev[10],
                        "created_at": _iso(ev[11]),
                    }
                    for ev in cursor.fetchall()
                ]

        if case_row is not None:
            handoff_dict = _open_handoff(case_row[3])
        else:
            handoff_model = build_handoff_payload(
                handoff_id=f"virtual-{dispute_id}",
                dispute=dispute,
                organization_id=organization_id,
                payer_name=payer_name,
                source_event="DISPUTE_RECORD",
                workflow_execution_id=wf_bundle["workflow_id"] if wf_bundle else None,
                claim_record_id=dispute["claimRecordId"],
                workflow_state=wf_bundle["workflow_state"] if wf_bundle else None,
                agent_status=wf_bundle["agent_status"] if wf_bundle else None,
                workflow_status=wf_bundle["overall_status"] if wf_bundle else "REGISTERED",
                errors=wf_bundle["errors"] if wf_bundle else [],
                trace_id=wf_bundle["trace_id"] if wf_bundle else None,
                created_at=dispute["createdAt"],
                updated_at=dispute["updatedAt"],
            )
            handoff_dict = decimal_safe_json_value(handoff_model.model_dump(mode="python"))

        # Ensure live agent_catalog matches current workflow_state if case hasn't re-synced yet
        if wf_bundle:
            catalog = [
                entry.model_dump(mode="python")
                for entry in build_agent_catalog(
                    wf_bundle["agent_status"], wf_bundle["workflow_state"]
                )
            ]
        else:
            catalog = handoff_dict.get("agent_catalog", [])

        review_lifecycle = (
            wf_bundle["workflow_state"].get("review_lifecycle")
            if wf_bundle
            else handoff_dict.get("outputs", {}).get("review_lifecycle")
        )

        case_summary = {
            "caseId": str(case_row[0]) if case_row else None,
            "disputeId": dispute_id,
            "organizationId": organization_id,
            "payer": payer_name,
            "provider": dispute["provider"],
            "claimId": dispute["claimId"],
            "claimRecordId": str(resolved_claim_uuid) if resolved_claim_uuid else None,
            "workflowExecutionId": wf_bundle["workflow_id"] if wf_bundle else (
                str(case_row[29]) if case_row and case_row[29] else None
            ),
            "workflowStatus": wf_bundle["overall_status"] if wf_bundle else "REGISTERED",
            "handoffSchemaVersion": case_row[1] if case_row else handoff_dict["schema_version"],
            "handoffStatus": case_row[2] if case_row else derive_handoff_status(
                workflow_execution_id=wf_bundle["workflow_id"] if wf_bundle else None,
                workflow_status=wf_bundle["overall_status"] if wf_bundle else "REGISTERED",
            ),
            "sourceEvent": case_row[4] if case_row else "DISPUTE_RECORD",
            "negotiationStatus": case_row[6] if case_row else "NOT_STARTED",
            "idrStatus": case_row[7] if case_row else "NOT_REQUIRED",
            "settlementAmount": _money(case_row[8]) if case_row else None,
            "settlementTerms": case_row[9] if case_row else None,
            "settlementApprovedBy": case_row[10] if case_row else None,
            "settlementApprovedAt": _iso(case_row[11]) if case_row else None,
            "settlementFulfillmentStatus": case_row[12] if case_row else "NOT_APPLICABLE",
            "settlementFulfillmentReference": case_row[13] if case_row else None,
            "settlementFulfilledAt": _iso(case_row[14]) if case_row else None,
            "idrAuthorizedBy": case_row[15] if case_row else None,
            "idrAuthorizedAt": _iso(case_row[16]) if case_row else None,
            "idrAuthorizationReason": case_row[17] if case_row else None,
            "idrSubmittedBy": case_row[18] if case_row else None,
            "idrSubmittedAt": _iso(case_row[19]) if case_row else None,
            "idrReference": case_row[20] if case_row else None,
            "idrDeterminationOutcome": case_row[21] if case_row else None,
            "idrDeterminationAmount": _money(case_row[22]) if case_row else None,
            "idrDeterminationNotes": case_row[23] if case_row else None,
            "idrDeterminationAt": _iso(case_row[24]) if case_row else None,
            "closedBy": case_row[25] if case_row else None,
            "closedAt": _iso(case_row[26]) if case_row else None,
            "handoffCreatedAt": _iso(case_row[27]) if case_row else dispute["createdAt"],
            "handoffUpdatedAt": _iso(case_row[28]) if case_row else dispute["updatedAt"],
            "negotiationStartedAt": _iso(case_row[32]) if case_row else None,
            "negotiationDeadlineAt": _iso(case_row[33]) if case_row else None,
            "negotiationCompletedAt": _iso(case_row[34]) if case_row else None,
            "idrSelectionStartedAt": _iso(case_row[35]) if case_row else None,
            "idrSelectionDeadlineAt": _iso(case_row[36]) if case_row else None,
            "idrSelectedEntity": case_row[37] if case_row else None,
            "idrSelectedBy": case_row[38] if case_row else None,
            "idrSelectedAt": _iso(case_row[39]) if case_row else None,
            "eobSubmittedAt": _iso(case_row[40]) if case_row else None,
            "eobSubmittedBy": case_row[41] if case_row else None,
            "eobDocumentRef": case_row[42] if case_row else None,
            "eobSubmissionStatus": (case_row[43] or "NOT_SUBMITTED") if case_row else "NOT_SUBMITTED",
            "paymentStatus": (case_row[44] or "NOT_APPLICABLE") if case_row else "NOT_APPLICABLE",
            "paymentReference": case_row[45] if case_row else None,
            "paymentAmount": _money(case_row[46]) if case_row else None,
            "paymentProcessedAt": _iso(case_row[47]) if case_row else None,
            "remittanceReference": case_row[48] if case_row else None,
        }

        return decimal_safe_json_value(
            {
                "case": case_summary,
                "dispute": dispute,
                "claim": linked_claim,
                "handoff": handoff_dict,
                "agentCatalog": catalog,
                "reviewLifecycle": review_lifecycle,
                "negotiationEvents": negotiation_events,
            }
        )
    finally:
        connection.close()
