"""Durable workflow execution records with encrypted PHI-bearing state."""

from collections.abc import Mapping
import base64
import json
import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from psycopg2 import Binary
from psycopg2.extras import Json

from backend.app.core.database import get_db_connection
from backend.app.core.workflow_crypto import (
    decrypt_workflow_value,
    encrypt_workflow_value,
)
from backend.app.modules.payer_crm.repositories.crm_repository import (
    upsert_case_in_cursor,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    json_dumps_with_decimals,
    restore_financial_json_values,
)
from backend.app.modules.payer_preidr.services.workflow_failure_service import (
    is_retryable_failure,
)


LEASE_SECONDS = 300
MAX_RECOVERY_RETRIES = 3
def _seal_json(value: Any) -> bytes:
    return encrypt_workflow_value(
        json_dumps_with_decimals(value, separators=(",", ":")).encode("utf-8")
    )


def _open_json(value: bytes) -> Any:
    return restore_financial_json_values(
        json.loads(decrypt_workflow_value(bytes(value)).decode("utf-8"))
    )


def create_or_get_execution(
    execution_id: str,
    idempotency_key: str,
    request_hash: str,
    intake_payload: dict[str, Any],
    document_extension: str,
    document_content: bytes,
    organization_id: str,
    trace_id: str | None = None,
    communication_draft: str | None = None,
    generate_communication_draft: bool = False,
    communication_template: str = "GENERAL_REVIEW",
    audit_actor: str | None = None,
    document_filename: str | None = None,
    document_id: str | None = None,
    upload_sha256: str | None = None,
    uploaded_documents: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    stored_key = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    initial_state: dict[str, Any] = {
        key: value
        for key, value in (
            ("communication_draft", communication_draft),
            ("generate_communication_draft", generate_communication_draft),
            ("communication_template", communication_template),
            ("audit_actor", audit_actor),
            ("document_filename", document_filename),
            ("document_id", document_id),
            ("upload_sha256", upload_sha256),
        )
        if value is not None and value is not False
    }
    if uploaded_documents:
        initial_state["uploaded_documents"] = [
            {
                **{
                    key: value
                    for key, value in document.items()
                    if key != "content"
                },
                "content_base64": base64.b64encode(document["content"]).decode("ascii"),
            }
            for document in uploaded_documents
        ]
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO workflow_executions (
                        id, idempotency_key, request_hash, intake_payload,
                        trace_id,
                        document_extension, document_content, workflow_state,
                        organization_id, agent_status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (organization_id, idempotency_key) DO NOTHING
                    """,
                    (
                        UUID(execution_id),
                        stored_key,
                        request_hash,
                        Binary(_seal_json(intake_payload)),
                        trace_id,
                        document_extension,
                        Binary(encrypt_workflow_value(document_content)),
                        Binary(
                            _seal_json(initial_state)
                        ),
                        UUID(organization_id),
                        Json(
                            {
                                agent: "PENDING"
                                for agent in (
                                    "PY-01",
                                    "PY-02",
                                    "PY-03",
                                    "PY-04",
                                    "PY-05",
                                    "PY-06",
                                    "PY-07",
                                    "PY-08",
                                    "PY-09",
                                    "PY-10",
                                    "PY-11",
                                    "PY-12",
                                    "PY-13",
                                    "PY-14",
                                    "PY-15",
                                    "PY-16",
                                )
                            }
                        ),
                    ),
                )
                created = cursor.rowcount == 1
                if created:
                    cursor.execute(
                        """
                        INSERT INTO workflow_execution_events
                            (workflow_id, stage, status, retry_count)
                        VALUES (%s, 'STARTED', 'PENDING', 0)
                        """,
                        (UUID(execution_id),),
                    )
                cursor.execute(
                    """
                    SELECT id, request_hash
                    FROM workflow_executions
                    WHERE organization_id = %s AND idempotency_key = %s
                    """,
                    (UUID(organization_id), stored_key),
                )
                row = cursor.fetchone()
        if row is None:
            raise RuntimeError("Workflow execution could not be loaded.")
        if row[1] != request_hash:
            raise IdempotencyConflict(
                "The idempotency key has already been used for a different request."
            )
        return {"id": str(row[0]), "request_hash": row[1], "created": created}
    finally:
        connection.close()


def get_execution(execution_id: str, organization_id: str) -> dict[str, Any] | None:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, request_hash, dispute_id, current_stage,
                       overall_status, agent_status, error_details,
                       retry_count, recovery_status, intake_payload,
                       document_extension, document_content, workflow_state,
                       lease_token, lease_expires_at, started_at, completed_at,
                       trace_id
                FROM workflow_executions
                WHERE id = %s AND organization_id = %s
                """,
                (UUID(execution_id), UUID(organization_id)),
            )
            row = cursor.fetchone()
        return _record(row) if row else None
    finally:
        connection.close()


def get_execution_result(
    execution_id: str,
    organization_id: str,
) -> dict[str, Any] | None:
    """Load only the tenant-scoped result state, without document or intake blobs."""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT overall_status, agent_status, error_details, workflow_state
                FROM workflow_executions
                WHERE id = %s AND organization_id = %s
                """,
                (UUID(execution_id), UUID(organization_id)),
            )
            row = cursor.fetchone()
        if row is None:
            return None

        workflow_state = _open_json(row[3])
        if not isinstance(workflow_state, dict):
            raise RuntimeError("Stored workflow result state is invalid.")
        if not isinstance(row[1], dict) or not isinstance(row[2], list):
            raise RuntimeError("Stored workflow result metadata is invalid.")

        return {
            "workflow_status": row[0],
            "agent_status": row[1],
            "errors": row[2],
            "workflow_state": workflow_state,
        }
    finally:
        connection.close()


def _record(row) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "request_hash": row[1],
        "dispute_id": row[2],
        "current_stage": row[3],
        "overall_status": row[4],
        "agent_status": row[5],
        "error_details": row[6],
        "retry_count": row[7],
        "recovery_status": row[8],
        "intake_payload": _open_json(row[9]),
        "document_extension": row[10],
        "document_content": decrypt_workflow_value(bytes(row[11])),
        "workflow_state": _open_json(row[12]),
        "lease_token": str(row[13]) if row[13] else None,
        "lease_expires_at": row[14],
        "started_at": row[15],
        "completed_at": row[16],
        "trace_id": row[17],
    }


class IdempotencyConflict(Exception):
    """Raised when a key is reused for a different request body."""


def claim_execution(execution_id: str, organization_id: str) -> dict[str, Any]:
    """Acquire a bounded lease; active or completed records are not re-run."""
    lease_token = str(uuid4())
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT overall_status, lease_expires_at, retry_count,
                           error_details, agent_status, workflow_state
                    FROM workflow_executions
                    WHERE id = %s AND organization_id = %s
                    FOR UPDATE
                    """,
                    (UUID(execution_id), UUID(organization_id)),
                )
                row = cursor.fetchone()
                if row is None:
                    return {"state": "NOT_FOUND"}
                status, lease_until, retries, errors, agents, saved_state = row
                if status == "COMPLETED":
                    return {"state": "COMPLETED"}
                if status == "RUNNING" and lease_until and lease_until > datetime.now(timezone.utc):
                    return {"state": "RUNNING"}
                recovering = status in ("RUNNING", "FAILED", "PARTIAL")
                retryable = any(is_retryable_failure(error) for error in (errors or []))
                if status in ("FAILED", "PARTIAL") and (
                    not retryable or retries >= MAX_RECOVERY_RETRIES
                ):
                    cursor.execute(
                        """
                        UPDATE workflow_executions
                        SET recovery_status = 'BLOCKED',
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s AND organization_id = %s
                        """,
                        (UUID(execution_id), UUID(organization_id)),
                    )
                    cursor.execute(
                        """
                        INSERT INTO workflow_execution_events
                            (workflow_id, stage, status, retry_count)
                        VALUES (%s, 'RECOVERY', 'BLOCKED', %s)
                        """,
                        (UUID(execution_id), retries),
                    )
                    return {"state": "BLOCKED"}
                cursor.execute(
                    """
                    UPDATE workflow_executions
                    SET overall_status = 'RUNNING',
                        recovery_status = %s,
                        retry_count = retry_count + %s,
                        started_at = COALESCE(started_at, CURRENT_TIMESTAMP),
                        completed_at = NULL,
                        lease_token = %s,
                        lease_expires_at = CURRENT_TIMESTAMP + (%s * INTERVAL '1 second'),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        "RECOVERING" if recovering else "NOT_REQUIRED",
                        int(recovering),
                        UUID(lease_token),
                        LEASE_SECONDS,
                        UUID(execution_id),
                        UUID(organization_id),
                    ),
                )
                if recovering:
                    cursor.execute(
                        """
                        INSERT INTO workflow_execution_events
                            (workflow_id, stage, status, retry_count)
                        VALUES (%s, 'RECOVERY', 'RECOVERING', %s)
                        """,
                        (UUID(execution_id), retries + 1),
                    )
        return {"state": "CLAIMED", "lease_token": lease_token}
    finally:
        connection.close()


def checkpoint(
    execution_id: str,
    organization_id: str,
    lease_token: str,
    stage: str,
    agent_status: dict[str, str],
    errors: list[dict[str, Any]],
    workflow_state: dict[str, Any],
    overall_status: str = "RUNNING",
    dispute_id: str | None = None,
) -> None:
    terminal = overall_status in ("COMPLETED", "PARTIAL", "FAILED")
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE workflow_executions
                    SET current_stage = %s,
                        overall_status = %s,
                        agent_status = %s,
                        error_details = %s,
                        workflow_state = %s,
                        dispute_id = COALESCE(%s, dispute_id),
                        recovery_status = CASE
                            WHEN recovery_status = 'RECOVERING' AND %s = 'COMPLETED'
                                THEN 'RECOVERED'
                            WHEN recovery_status = 'RECOVERING' AND %s IN ('FAILED', 'PARTIAL')
                                AND NOT %s
                                THEN 'BLOCKED'
                            ELSE recovery_status
                        END,
                        completed_at = CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE NULL END,
                        lease_token = CASE WHEN %s THEN NULL ELSE lease_token END,
                        lease_expires_at = CASE
                            WHEN %s THEN NULL
                            ELSE CURRENT_TIMESTAMP + (%s * INTERVAL '1 second')
                        END,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND organization_id = %s AND lease_token = %s
                    """,
                    (
                        stage,
                        overall_status,
                        Json(agent_status),
                        Json(errors),
                        Binary(_seal_json(workflow_state)),
                        dispute_id,
                        overall_status,
                        overall_status,
                        any(is_retryable_failure(error) for error in errors),
                        terminal,
                        terminal,
                        terminal,
                        LEASE_SECONDS,
                        UUID(execution_id),
                        UUID(organization_id),
                        UUID(lease_token),
                    ),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Workflow execution lease was lost.")
                cursor.execute(
                    """
                    INSERT INTO workflow_execution_events
                        (workflow_id, stage, status, error_code, retry_count, duration_ms)
                    SELECT id, %s, %s, %s, retry_count, %s
                    FROM workflow_executions
                    WHERE id = %s AND organization_id = %s
                    """,
                    (
                        stage,
                        (
                            overall_status
                            if stage == "FINALIZE"
                            else agent_status.get(stage, overall_status)
                        ),
                        errors[-1].get("code") if errors else None,
                        workflow_state.get("last_duration_ms"),
                        UUID(execution_id),
                        UUID(organization_id),
                    ),
                )
                dispute_snapshot = workflow_state.get("dispute")
                if dispute_id and isinstance(dispute_snapshot, Mapping):
                    upsert_case_in_cursor(
                        cursor,
                        dispute=dispute_snapshot,
                        organization_id=organization_id,
                        source_event=(
                            "WORKFLOW_FINALIZE"
                            if stage == "FINALIZE"
                            else "WORKFLOW_CHECKPOINT"
                        ),
                        workflow_execution_id=execution_id,
                        workflow_state=workflow_state,
                        agent_status=agent_status,
                        workflow_status=overall_status,
                        errors=errors,
                    )
    finally:
        connection.close()


def get_execution_history(
    execution_id: str,
    organization_id: str,
) -> list[dict[str, Any]]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT e.stage, e.status, e.error_code, e.retry_count, e.created_at
                FROM workflow_execution_events AS e
                JOIN workflow_executions AS w ON w.id = e.workflow_id
                WHERE e.workflow_id = %s AND w.organization_id = %s
                ORDER BY e.created_at, e.id
                """,
                (UUID(execution_id), UUID(organization_id)),
            )
            rows = cursor.fetchall()
        return [
            {
                "stage": row[0],
                "status": row[1],
                "error_code": row[2],
                "retry_count": row[3],
                "created_at": row[4].isoformat(),
            }
            for row in rows
        ]
    finally:
        connection.close()


def get_execution_status(
    execution_id: str,
    organization_id: str,
) -> dict[str, Any] | None:
    """Return execution metadata and safe errors without decrypting stored PHI."""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, dispute_id, current_stage, overall_status,
                       agent_status, started_at, completed_at, error_details,
                       retry_count, recovery_status, trace_id, created_at, updated_at
                FROM workflow_executions
                WHERE id = %s AND organization_id = %s
                """,
                (UUID(execution_id), UUID(organization_id)),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return {
            "workflow_id": str(row[0]),
            "dispute_id": row[1],
            "current_stage": row[2],
            "workflow_status": row[3],
            "agent_status": row[4],
            "started_at": row[5].isoformat() if row[5] else None,
            "completed_at": row[6].isoformat() if row[6] else None,
            "errors": row[7],
            "retry_count": row[8],
            "recovery_status": row[9],
            "trace_id": row[10],
            "created_at": row[11].isoformat(),
            "updated_at": row[12].isoformat(),
        }
    finally:
        connection.close()
