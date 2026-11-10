from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
import json
from uuid import UUID

from psycopg2.extras import Json

from backend.app.core.database import get_db_connection


class DuplicateDisputeError(Exception):
    """Raised when a matching dispute already exists at insert time."""

    def __init__(self, matches: list[dict[str, object]]):
        super().__init__("A matching dispute already exists.")
        self.matches = matches


def _value(value):
    """Convert blank values to SQL NULL."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def find_existing_disputes(
    payload: Mapping[str, object],
    organization_id: str,
) -> list[dict[str, object]]:
    """Find existing disputes matching all four duplicate-check fields."""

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
                WHERE LOWER(BTRIM(claim_id)) = LOWER(BTRIM(%s))
                  AND LOWER(BTRIM(provider)) = LOWER(BTRIM(%s))
                  AND LOWER(BTRIM(member)) = LOWER(BTRIM(%s))
                  AND service_date = %s::date
                  AND organization_id = %s
                """,
                (claim_id, provider, member, service_date, UUID(organization_id)),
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


def save_dispute(
    dispute: Mapping[str, object],
    organization_id: str,
    workflow_execution_id: str | None = None,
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
                Decimal(str(dispute[field]))
                if _value(dispute.get(field)) is not None
                else None
            )
            for field in amount_fields
        }
        if any(value is not None and not value.is_finite() for value in amounts.values()):
            raise ValueError("Amounts must be finite decimals.")
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Dispute contains an invalid amount.") from exc

    tenant_id = UUID(organization_id)
    connection = get_db_connection()

    try:
        with connection:
            with connection.cursor() as cursor:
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
                        organization_id
                    )
                    VALUES (
                        %(id)s, %(claim_id)s, %(provider)s, %(member)s,
                        %(service_date)s, %(received_date)s, %(deadline)s,
                        %(assigned_user)s, %(amount)s, %(billed_amount)s,
                        %(allowed_amount)s, %(paid_amount)s, %(adjustments)s,
                        %(member_responsibility)s, %(reason)s, %(current_stage)s,
                        %(status)s, %(priority)s, %(claim_type)s, %(place_of_service)s,
                        %(claim_review_complete)s, %(claim)s, %(workflow_execution_id)s,
                        %(organization_id)s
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
                        "claim": Json(dispute.get("claim") or {}),
                        "workflow_execution_id": (
                            UUID(workflow_execution_id)
                            if workflow_execution_id
                            else None
                        ),
                        "organization_id": tenant_id,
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
        money = lambda value: float(value) if value is not None else ""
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
            "claim": row[21] or {},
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
