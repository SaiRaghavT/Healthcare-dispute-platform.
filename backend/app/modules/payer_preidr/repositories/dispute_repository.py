from collections.abc import Mapping
from datetime import date
import hashlib
import json
from typing import Any
from uuid import UUID

from psycopg2.extras import Json

from backend.app.core.database import get_db_connection
from backend.app.modules.payer_crm.repositories.crm_repository import (
    link_workflow_in_cursor,
    upsert_case_in_cursor,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    FinancialAmountError,
    json_dumps_with_decimals,
    parse_financial_amount,
    restore_financial_json_values,
)


class DuplicateDisputeError(Exception):
    """Raised when a matching dispute already exists at insert time."""

    def __init__(self, matches: list[dict[str, object]]):
        super().__init__("A matching dispute already exists.")
        self.matches = matches


class IdempotencyConflict(Exception):
    """Raised when an idempotency key is reused with differing request payload."""



def _value(value):
    """Convert blank values to SQL NULL."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def find_existing_disputes(
    payload: Mapping[str, object],
    organization_id: str,
) -> list[dict[str, object]]:
    """Find exact matches and compatible partial identities for manual review."""

    claim_id = _value(payload.get("claimId"))
    provider = _value(payload.get("provider"))
    member = _value(payload.get("member"))
    service_date = _service_date(payload.get("serviceDate"))

    if not all((claim_id, provider, member, service_date)):
        return []

    connection = get_db_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, claim_id, provider, member, service_date
                FROM disputes
                WHERE organization_id = %s
                  AND (
                    (
                      LOWER(BTRIM(claim_id)) = LOWER(BTRIM(%s))
                      AND LOWER(BTRIM(provider)) = LOWER(BTRIM(%s))
                      AND LOWER(BTRIM(member)) = LOWER(BTRIM(%s))
                      AND service_date = %s::date
                    )
                    OR (
                      (claim_id IS NULL OR BTRIM(claim_id) = ''
                       OR LOWER(BTRIM(claim_id)) = LOWER(BTRIM(%s)))
                      AND (provider IS NULL OR BTRIM(provider) = ''
                       OR LOWER(BTRIM(provider)) = LOWER(BTRIM(%s)))
                      AND (member IS NULL OR BTRIM(member) = ''
                       OR LOWER(BTRIM(member)) = LOWER(BTRIM(%s)))
                      AND (service_date IS NULL OR service_date = %s::date)
                      AND (
                        claim_id IS NULL OR BTRIM(claim_id) = ''
                        OR provider IS NULL OR BTRIM(provider) = ''
                        OR member IS NULL OR BTRIM(member) = ''
                        OR service_date IS NULL
                      )
                    )
                  )
                """,
                (
                    UUID(organization_id),
                    claim_id,
                    provider,
                    member,
                    service_date,
                    claim_id,
                    provider,
                    member,
                    service_date,
                ),
            )

            rows = cursor.fetchall()

        return [
            {
                "id": row[0],
                "claimId": row[1],
                "provider": row[2],
                "member": row[3],
                "serviceDate": row[4].isoformat() if row[4] else "",
            }
            for row in rows
        ]
    finally:
        connection.close()


def find_historical_disputes(
    dispute_id: str,
    organization_id: str,
    limit: int = 500,
) -> list[dict[str, object]]:
    """Load bounded, tenant-scoped non-member historical fields for similarity."""
    if not isinstance(dispute_id, str) or not dispute_id.strip():
        raise ValueError("A dispute ID is required for historical lookup.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("Historical dispute limit must be between 1 and 500.")

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, claim_id, provider, service_date, billed_amount,
                       allowed_amount, paid_amount, reason, current_stage,
                       status, claim_type, place_of_service,
                       claim -> 'diagnosisCodes',
                       claim -> 'procedureCodes'
                FROM disputes
                WHERE organization_id = %s AND id <> %s
                ORDER BY created_at DESC, id
                LIMIT %s
                """,
                (UUID(organization_id), dispute_id, limit),
            )
            rows = cursor.fetchall()
        return [
            {
                "id": row[0],
                "claim_id": row[1],
                "provider": row[2],
                "service_date": row[3].isoformat() if row[3] else None,
                "billed_amount": row[4],
                "allowed_amount": row[5],
                "paid_amount": row[6],
                "reason": row[7],
                "current_stage": row[8],
                "status": row[9],
                "claim_type": row[10],
                "place_of_service": row[11],
                "claim": {
                    "diagnosisCodes": row[12] or [],
                    "procedureCodes": row[13] or [],
                },
            }
            for row in rows
        ]
    finally:
        connection.close()


def _service_date(value: object) -> date | None:
    value = _value(value)
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())


def _duplicate_rows(
    cursor,
    dispute: Mapping[str, object],
    organization_id: UUID,
) -> list[dict[str, object]]:
    cursor.execute(
        """
        SELECT id, claim_id, provider, member, service_date
        FROM disputes
        WHERE LOWER(BTRIM(claim_id)) = LOWER(BTRIM(%s))
          AND LOWER(BTRIM(provider)) = LOWER(BTRIM(%s))
          AND LOWER(BTRIM(member)) = LOWER(BTRIM(%s))
          AND service_date = %s::date
          AND organization_id = %s
        """,
        (
            _value(dispute.get("claimId")),
            _value(dispute.get("provider")),
            _value(dispute.get("member")),
            _service_date(dispute.get("serviceDate")),
            organization_id,
        ),
    )
    return [
        {
            "id": row[0],
            "claimId": row[1],
            "provider": row[2],
            "member": row[3],
            "serviceDate": row[4].isoformat() if row[4] else "",
        }
        for row in cursor.fetchall()
    ]


def find_dispute_by_idempotency_key(
    idempotency_key: str,
    organization_id: str,
) -> dict[str, Any] | None:
    """Retrieve an existing dispute by its organization-scoped idempotency key."""
    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        return None
    stored_key = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, claim_id, provider, member, service_date, received_date,
                       deadline, assigned_user, amount, billed_amount, allowed_amount,
                       paid_amount, adjustments, member_responsibility, reason,
                       current_stage, status, priority, claim_type, place_of_service,
                       claim_review_complete, claim
                FROM disputes
                WHERE organization_id = %s
                  AND claim -> '_idempotency' ->> 'key' = %s
                LIMIT 1
                """,
                (tenant_id, stored_key),
            )
            row = cursor.fetchone()
            if not row:
                return None
            claim_data = row[21] or {}
            idemp_meta = claim_data.get("_idempotency") or {}
            cleaned_claim = {k: v for k, v in claim_data.items() if k != "_idempotency"}
            dispute = {
                "id": row[0],
                "claimId": row[1] or "",
                "provider": row[2] or "",
                "member": row[3] or "",
                "serviceDate": row[4].isoformat() if row[4] else "",
                "receivedDate": row[5].isoformat() if row[5] else "",
                "deadline": row[6].isoformat() if row[6] else "",
                "assignedUser": row[7] or "",
                "amount": row[8],
                "billedAmount": row[9],
                "allowedAmount": row[10],
                "paidAmount": row[11],
                "adjustments": row[12],
                "memberResponsibility": row[13],
                "reason": row[14] or "",
                "currentStage": row[15],
                "status": row[16],
                "priority": row[17] or "",
                "claimType": row[18] or "",
                "pos": row[19] or "",
                "claimReviewComplete": row[20],
                "claim": cleaned_claim,
            }
            return {
                "dispute": dispute,
                "request_hash": idemp_meta.get("hash"),
            }
    finally:
        connection.close()


def save_dispute(
    dispute: Mapping[str, object],
    organization_id: str,
    workflow_execution_id: str | None = None,
    claim_record_id: str | None = None,
    idempotency_key: str | None = None,
    request_hash: str | None = None,
) -> None:
    """Save a dispute and its audit history in one transaction."""

    amount_fields = (
        "amount",
        "billedAmount",
        "allowedAmount",
        "paidAmount",
        "adjustments",
        "memberResponsibility",
    )

    try:
        amounts = {
            field: (
                parse_financial_amount(dispute[field])
                if _value(dispute.get(field)) is not None
                else None
            )
            for field in amount_fields
        }
    except FinancialAmountError as exc:
        raise ValueError("Dispute contains an invalid amount.") from exc

    tenant_id = UUID(organization_id)
    connection = get_db_connection()

    try:
        with connection:
            with connection.cursor() as cursor:
                stored_idempotency_key = (
                    hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
                    if idempotency_key
                    else None
                )
                if stored_idempotency_key:
                    idemp_lock_key = f"idempotency:{tenant_id}:{stored_idempotency_key}"
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        (idemp_lock_key,),
                    )
                    cursor.execute(
                        """
                        SELECT id, claim
                        FROM disputes
                        WHERE organization_id = %s
                          AND claim -> '_idempotency' ->> 'key' = %s
                        LIMIT 1
                        """,
                        (tenant_id, stored_idempotency_key),
                    )
                    existing_idemp_row = cursor.fetchone()
                    if existing_idemp_row:
                        existing_claim = existing_idemp_row[1] or {}
                        existing_idemp = existing_claim.get("_idempotency") or {}
                        if existing_idemp.get("hash") != request_hash:
                            raise IdempotencyConflict(
                                "The idempotency key has already been used for a different request."
                            )
                        return

                duplicate_fields = (
                    _value(dispute.get("claimId")),
                    _value(dispute.get("provider")),
                    _value(dispute.get("member")),
                    _service_date(dispute.get("serviceDate")),
                )
                if all(value is not None for value in duplicate_fields):
                    lock_key = json.dumps(
                        [str(tenant_id), *[str(value).strip().lower() for value in duplicate_fields]],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        (lock_key,),
                    )
                    matches = _duplicate_rows(cursor, dispute, tenant_id)
                    if matches:
                        raise DuplicateDisputeError(matches)

                claim_data = dict(dispute.get("claim") or {})
                if stored_idempotency_key:
                    claim_data["_idempotency"] = {
                        "key": stored_idempotency_key,
                        "hash": request_hash,
                    }

                cursor.execute(
                    """
                    INSERT INTO disputes (
                        id, claim_id, provider, member,
                        service_date, received_date, deadline,
                        assigned_user, amount, billed_amount,
                        allowed_amount, paid_amount, adjustments,
                        member_responsibility, reason, current_stage,
                        status, priority, claim_type, place_of_service,
                        claim_review_complete, claim, workflow_execution_id,
                        organization_id, claim_record_id
                    )
                    VALUES (
                        %(id)s, %(claim_id)s, %(provider)s, %(member)s,
                        %(service_date)s, %(received_date)s, %(deadline)s,
                        %(assigned_user)s, %(amount)s, %(billed_amount)s,
                        %(allowed_amount)s, %(paid_amount)s, %(adjustments)s,
                        %(member_responsibility)s, %(reason)s, %(current_stage)s,
                        %(status)s, %(priority)s, %(claim_type)s, %(place_of_service)s,
                        %(claim_review_complete)s, %(claim)s, %(workflow_execution_id)s,
                        %(organization_id)s, %(claim_record_id)s
                    )
                    """,
                    {
                        "id": dispute["id"],
                        "claim_id": _value(dispute.get("claimId")),
                        "provider": _value(dispute.get("provider")),
                        "member": _value(dispute.get("member")),
                        "service_date": _value(dispute.get("serviceDate")),
                        "received_date": _value(dispute.get("receivedDate")),
                        "deadline": _value(dispute.get("deadline")),
                        "assigned_user": _value(dispute.get("assignedUser")),
                        "amount": amounts["amount"],
                        "billed_amount": amounts["billedAmount"],
                        "allowed_amount": amounts["allowedAmount"],
                        "paid_amount": amounts["paidAmount"],
                        "adjustments": amounts["adjustments"],
                        "member_responsibility": amounts["memberResponsibility"],
                        "reason": _value(dispute.get("reason")),
                        "current_stage": dispute["currentStage"],
                        "status": dispute["status"],
                        "priority": _value(dispute.get("priority")),
                        "claim_type": _value(dispute.get("claimType")),
                        "place_of_service": _value(dispute.get("pos")),
                        "claim_review_complete": bool(
                            dispute.get("claimReviewComplete", False)
                        ),
                        "claim": Json(
                            claim_data,
                            dumps=json_dumps_with_decimals,
                        ),
                        "workflow_execution_id": (
                            UUID(workflow_execution_id)
                            if workflow_execution_id
                            else None
                        ),
                        "organization_id": tenant_id,
                        "claim_record_id": UUID(claim_record_id) if claim_record_id else None,
                    },
                )

                for event in dispute.get("auditHistory", []):
                    cursor.execute(
                        """
                        INSERT INTO dispute_audit_history (
                            dispute_id, event_date, event_timestamp,
                            action, user_name
                        )
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (
                            dispute["id"],
                            event["date"],
                            event["timestamp"],
                            event["action"],
                            event["user"],
                        ),
                    )

                audit_events = dispute.get("auditHistory") or []
                first_actor = (
                    str(audit_events[0].get("user"))
                    if audit_events and isinstance(audit_events[0], Mapping) and audit_events[0].get("user")
                    else None
                )
                upsert_case_in_cursor(
                    cursor,
                    dispute=dispute,
                    organization_id=organization_id,
                    source_event="CLAIM_DISPUTE_INITIATION" if claim_record_id else "PY01_INTAKE",
                    workflow_execution_id=workflow_execution_id,
                    claim_record_id=claim_record_id,
                    actor_subject=first_actor,
                    idempotency_key=stored_idempotency_key,
                )
    finally:
        connection.close()


def find_dispute_by_workflow_execution_id(
    workflow_execution_id: str,
    organization_id: str,
) -> dict[str, object] | None:
    """Load an already-created dispute so recovery never repeats PY-01 writes."""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, claim_id, provider, member, service_date, received_date,
                       deadline, assigned_user, amount, billed_amount, allowed_amount,
                       paid_amount, adjustments, member_responsibility, reason,
                       current_stage, status, priority, claim_type, place_of_service,
                       claim_review_complete, claim
                FROM disputes
                WHERE workflow_execution_id = %s AND organization_id = %s
                """,
                (UUID(workflow_execution_id), UUID(organization_id)),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            cursor.execute(
                """
                SELECT event_date, event_timestamp, action, user_name
                FROM dispute_audit_history
                WHERE dispute_id = %s
                ORDER BY event_timestamp, id
                """,
                (row[0],),
            )
            audit_rows = cursor.fetchall()
        money = lambda value: value if value is not None else ""
        return {
            "id": row[0],
            "claimId": row[1] or "",
            "provider": row[2] or "",
            "member": row[3] or "",
            "serviceDate": row[4].isoformat() if row[4] else "",
            "receivedDate": row[5].isoformat() if row[5] else "",
            "deadline": row[6].isoformat() if row[6] else "",
            "assignedUser": row[7] or "",
            "amount": money(row[8]),
            "billedAmount": money(row[9]),
            "allowedAmount": money(row[10]),
            "paidAmount": money(row[11]),
            "adjustments": money(row[12]),
            "memberResponsibility": money(row[13]),
            "reason": row[14] or "",
            "currentStage": row[15],
            "status": row[16],
            "priority": row[17] or "",
            "claimType": row[18] or "",
            "pos": row[19] or "",
            "claimReviewComplete": row[20],
            "claim": restore_financial_json_values(row[21] or {}),
            "auditHistory": [
                {
                    "date": event[0].isoformat(),
                    "timestamp": event[1].isoformat(),
                    "action": event[2],
                    "user": event[3],
                }
                for event in audit_rows
            ],
        }
    finally:
        connection.close()


def find_dispute_by_claim_record_id(
    claim_record_id: str,
    organization_id: str,
) -> dict[str, object] | None:
    """Load a dispute only after a tenant member explicitly initiated it from a claim."""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT id,claim_id,provider,member,service_date,received_date,deadline,
                          assigned_user,amount,billed_amount,allowed_amount,paid_amount,
                          adjustments,member_responsibility,reason,current_stage,status,
                          priority,claim_type,place_of_service,claim_review_complete,claim
                   FROM disputes WHERE claim_record_id=%s AND organization_id=%s""",
                (UUID(claim_record_id), UUID(organization_id)),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return {
            "id": row[0], "claimId": row[1] or "", "provider": row[2] or "",
            "member": row[3] or "", "serviceDate": row[4].isoformat() if row[4] else "",
            "receivedDate": row[5].isoformat() if row[5] else "",
            "deadline": row[6].isoformat() if row[6] else "", "assignedUser": row[7] or "",
            "amount": row[8], "billedAmount": row[9], "allowedAmount": row[10],
            "paidAmount": row[11], "adjustments": row[12],
            "memberResponsibility": row[13], "reason": row[14] or "",
            "currentStage": row[15], "status": row[16], "priority": row[17] or "",
            "claimType": row[18] or "", "pos": row[19] or "",
            "claimReviewComplete": row[20], "claim": restore_financial_json_values(row[21] or {}),
        }
    finally:
        connection.close()


def link_claim_dispute_workflow(
    claim_record_id: str, organization_id: str, workflow_execution_id: str
) -> None:
    """Associate the active Pre-IDR execution with a formally initiated claim dispute."""
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """UPDATE disputes SET workflow_execution_id=%s,updated_at=NOW()
                       WHERE claim_record_id=%s AND organization_id=%s""",
                    (UUID(workflow_execution_id), UUID(claim_record_id), UUID(organization_id)),
                )
                if cursor.rowcount != 1:
                    raise LookupError("The tenant-scoped claim dispute was not found.")
                link_workflow_in_cursor(
                    cursor,
                    claim_record_id=claim_record_id,
                    organization_id=organization_id,
                    workflow_execution_id=workflow_execution_id,
                )
    finally:
        connection.close()


def list_crm_disputes(
    organization_id: str,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return a bounded, tenant-scoped CRM view with persisted workflow metadata."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("CRM dispute page size must be between 1 and 200.")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("CRM dispute offset must be non-negative.")

    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT d.id, d.claim_id, d.provider, d.member, d.service_date,
                       d.received_date, d.deadline, d.assigned_user, d.amount,
                       d.billed_amount, d.allowed_amount, d.paid_amount,
                       d.adjustments, d.member_responsibility, d.reason,
                       d.current_stage, d.status, d.priority, d.claim_type,
                       d.place_of_service, d.claim_review_complete, d.claim_record_id,
                       d.workflow_execution_id, w.overall_status, w.agent_status
                FROM disputes AS d
                LEFT JOIN LATERAL (
                    SELECT execution.id, execution.overall_status, execution.agent_status
                    FROM workflow_executions AS execution
                    WHERE execution.organization_id = d.organization_id
                      AND (execution.id = d.workflow_execution_id OR execution.dispute_id = d.id)
                    ORDER BY CASE WHEN execution.id = d.workflow_execution_id THEN 0 ELSE 1 END,
                             execution.created_at DESC
                    LIMIT 1
                ) AS w ON TRUE
                WHERE d.organization_id = %s
                ORDER BY d.updated_at DESC, d.id
                LIMIT %s OFFSET %s
                """,
                (UUID(organization_id), limit, offset),
            )
            rows = cursor.fetchall()

        def money(value):
            return format(value, ".2f") if value is not None else None

        return [
            {
                "id": row[0],
                "claimId": row[1] or "",
                "provider": row[2] or "",
                "member": row[3] or "",
                "serviceDate": row[4].isoformat() if row[4] else None,
                "receivedDate": row[5].isoformat() if row[5] else None,
                "deadline": row[6].isoformat() if row[6] else None,
                "assignedUser": row[7] or "",
                "amount": money(row[8]),
                "billedAmount": money(row[9]),
                "allowedAmount": money(row[10]),
                "paidAmount": money(row[11]),
                "adjustments": money(row[12]),
                "memberResponsibility": money(row[13]),
                "reason": row[14] or "",
                "currentStage": row[15],
                "status": row[16],
                "priority": row[17] or "",
                "claimType": row[18] or "",
                "placeOfService": row[19] or "",
                "claimReviewComplete": row[20],
                "claimRecordId": str(row[21]) if row[21] else None,
                "workflowId": str(row[22]) if row[22] else None,
                "workflowStatus": row[23],
                "agentStatus": row[24] or {},
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_dispute_embeddings(
    organization_id: str,
    dispute_ids: list[str],
    embedding_model: str,
) -> dict[str, dict[str, Any]]:
    """Load persisted tenant-scoped dispute embeddings for a specific model."""
    cleaned_ids = [str(item).strip() for item in dispute_ids if isinstance(item, str) and str(item).strip()]
    if not cleaned_ids or not embedding_model.strip():
        return {}
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT dispute_id, embedding_provider, embedding_model, dimensions, content_hash, embedding
                FROM dispute_embeddings
                WHERE organization_id = %s
                  AND embedding_model = %s
                  AND dispute_id = ANY(%s)
                """,
                (tenant_id, embedding_model.strip(), cleaned_ids),
            )
            rows = cursor.fetchall()
        return {
            row[0]: {
                "dispute_id": row[0],
                "embedding_provider": row[1],
                "embedding_model": row[2],
                "dimensions": row[3],
                "content_hash": row[4],
                "embedding": [float(v) for v in (row[5] or [])],
            }
            for row in rows
        }
    finally:
        connection.close()


def upsert_dispute_embeddings(
    organization_id: str,
    records: list[dict[str, Any]],
) -> None:
    """Persist or refresh tenant-scoped dispute vector embeddings in PostgreSQL."""
    if not records:
        return
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                for rec in records:
                    vector = [float(v) for v in rec["embedding"]]
                    cursor.execute(
                        """
                        INSERT INTO dispute_embeddings (
                            dispute_id,
                            organization_id,
                            embedding_provider,
                            embedding_model,
                            dimensions,
                            content_hash,
                            embedding,
                            updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                        ON CONFLICT (dispute_id) DO UPDATE SET
                            embedding_provider = EXCLUDED.embedding_provider,
                            embedding_model = EXCLUDED.embedding_model,
                            dimensions = EXCLUDED.dimensions,
                            content_hash = EXCLUDED.content_hash,
                            embedding = EXCLUDED.embedding,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE dispute_embeddings.organization_id = EXCLUDED.organization_id
                        """,
                        (
                            str(rec["dispute_id"]),
                            tenant_id,
                            str(rec["embedding_provider"]),
                            str(rec["embedding_model"]),
                            int(rec["dimensions"]),
                            str(rec["content_hash"]),
                            vector,
                        ),
                    )
    finally:
        connection.close()
