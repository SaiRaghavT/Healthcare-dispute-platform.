"""Tenant-scoped PostgreSQL persistence and audit history for Pre-IDR rule configurations."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
from typing import Any
from uuid import UUID, uuid4

from backend.app.core.database import get_db_connection
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    evaluate_effective_window,
)


class RuleConfigurationNotFoundError(LookupError):
    """Raised when a tenant rule configuration record does not exist."""


class RuleConfigurationStateError(ValueError):
    """Raised when an invalid governance transition or validation error occurs."""


def _row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "organization_id": str(row[1]),
        "agent_id": row[2],
        "configuration_name": row[3],
        "ruleset_id": row[4],
        "rule_version": row[5],
        "effective_date": row[6].isoformat() if isinstance(row[6], date) else str(row[6]),
        "expiration_date": row[7].isoformat() if isinstance(row[7], date) else (str(row[7]) if row[7] else None),
        "approval_status": row[8],
        "approving_authority": row[9],
        "source_reference": row[10],
        "environment_scope": row[11],
        "config_payload": dict(row[12] or {}),
        "is_active": bool(row[13]),
        "created_by": row[14],
        "updated_by": row[15],
        "approved_by": row[16],
        "approved_at": row[17].isoformat() if isinstance(row[17], datetime) else None,
        "created_at": row[18].isoformat() if isinstance(row[18], datetime) else None,
        "updated_at": row[19].isoformat() if isinstance(row[19], datetime) else None,
        "rule_origin": (row[20] if len(row) > 20 and row[20] else "PRODUCTION"),
        "required_reviewer_role": (row[21] if len(row) > 21 and row[21] else "COMPLIANCE"),
    }


def list_tenant_rule_configurations(
    organization_id: str,
    *,
    agent_id: str | None = None,
    environment_scope: str | None = None,
) -> list[dict[str, Any]]:
    tenant_id = UUID(organization_id)
    clauses = ["organization_id = %s"]
    params: list[Any] = [tenant_id]
    if agent_id:
        clauses.append("agent_id = %s")
        params.append(agent_id)
    if environment_scope:
        clauses.append("environment_scope = %s")
        params.append(environment_scope)

    query = f"""
        SELECT id, organization_id, agent_id, configuration_name, ruleset_id,
               rule_version, effective_date, expiration_date, approval_status,
               approving_authority, source_reference, environment_scope,
               config_payload, is_active, created_by, updated_by,
               approved_by, approved_at, created_at, updated_at,
               rule_origin, required_reviewer_role
        FROM tenant_rule_configurations
        WHERE {' AND '.join(clauses)}
        ORDER BY agent_id ASC, is_active DESC, updated_at DESC
    """
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(query, tuple(params))
            return [_row_to_dict(row) for row in cursor.fetchall()]
    finally:
        connection.close()


def get_active_tenant_rule_configuration(
    organization_id: str,
    agent_id: str,
    *,
    environment_scope: str = "production",
) -> dict[str, Any] | None:
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, organization_id, agent_id, configuration_name, ruleset_id,
                       rule_version, effective_date, expiration_date, approval_status,
                       approving_authority, source_reference, environment_scope,
                       config_payload, is_active, created_by, updated_by,
                       approved_by, approved_at, created_at, updated_at,
                       rule_origin, required_reviewer_role
                FROM tenant_rule_configurations
                WHERE organization_id = %s
                  AND agent_id = %s
                  AND environment_scope = %s
                  AND is_active = TRUE
                LIMIT 1
                """,
                (tenant_id, agent_id, environment_scope),
            )
            row = cursor.fetchone()
            return _row_to_dict(row) if row else None
    finally:
        connection.close()


def get_active_tenant_rule_map(
    organization_id: str,
    *,
    environment_scope: str = "production",
) -> dict[str, dict[str, Any]]:
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, organization_id, agent_id, configuration_name, ruleset_id,
                       rule_version, effective_date, expiration_date, approval_status,
                       approving_authority, source_reference, environment_scope,
                       config_payload, is_active, created_by, updated_by,
                       approved_by, approved_at, created_at, updated_at,
                       rule_origin, required_reviewer_role
                FROM tenant_rule_configurations
                WHERE organization_id = %s
                  AND environment_scope = %s
                  AND is_active = TRUE
                """,
                (tenant_id, environment_scope),
            )
            rows = cursor.fetchall()
            return {row[2]: _row_to_dict(row) for row in rows}
    finally:
        connection.close()


def upsert_tenant_rule_configuration(
    organization_id: str,
    *,
    agent_id: str,
    configuration_name: str,
    ruleset_id: str,
    rule_version: str,
    effective_date: date,
    expiration_date: date | None,
    approval_status: str,
    approving_authority: str | None,
    source_reference: str,
    environment_scope: str,
    config_payload: dict[str, Any],
    activate: bool,
    actor_subject: str,
    actor_role: str,
    rule_origin: str = "PRODUCTION",
    required_reviewer_role: str = "COMPLIANCE",
) -> dict[str, Any]:
    tenant_id = UUID(organization_id)
    normalized_origin = str(rule_origin or "PRODUCTION").strip().upper()
    if normalized_origin not in ("PRODUCTION", "SYNTHETIC_DEMO"):
        raise RuleConfigurationStateError(
            f"Unsupported rule_origin '{rule_origin}'. Expected PRODUCTION or SYNTHETIC_DEMO."
        )
    normalized_reviewer_role = str(required_reviewer_role or "COMPLIANCE").strip() or "COMPLIANCE"
    if approval_status == "APPROVED" and (not approving_authority or not approving_authority.strip()):
        raise RuleConfigurationStateError(
            "approving_authority is required when saving an APPROVED rule configuration."
        )
    if (
        approval_status == "APPROVED"
        and normalized_origin != "SYNTHETIC_DEMO"
        and approving_authority
        and approving_authority.strip().upper().startswith("PENDING")
    ):
        raise RuleConfigurationStateError(
            "APPROVED production rules require a named approving_authority, not a PENDING placeholder."
        )
    if activate and approval_status != "APPROVED":
        raise RuleConfigurationStateError(
            "Only APPROVED configurations may be activated for execution."
        )
    if activate:
        win_ok, _, win_reason = evaluate_effective_window(
            effective_from=effective_date,
            effective_to=expiration_date,
        )
        if not win_ok:
            raise RuleConfigurationStateError(
                win_reason or "Cannot activate a rule configuration outside its active effective window."
            )

    approved_by = actor_subject if approval_status == "APPROVED" else None
    approved_at = datetime.now(timezone.utc) if approval_status == "APPROVED" else None

    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                if activate:
                    cursor.execute(
                        """
                        UPDATE tenant_rule_configurations
                        SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP
                        WHERE organization_id = %s
                          AND agent_id = %s
                          AND environment_scope = %s
                          AND is_active = TRUE
                        """,
                        (tenant_id, agent_id, environment_scope),
                    )
                config_id = uuid4()
                cursor.execute(
                    """
                    INSERT INTO tenant_rule_configurations (
                        id, organization_id, agent_id, configuration_name, ruleset_id,
                        rule_version, effective_date, expiration_date, approval_status,
                        approving_authority, source_reference, environment_scope,
                        config_payload, is_active, created_by, updated_by,
                        approved_by, approved_at, rule_origin, required_reviewer_role
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (organization_id, agent_id, environment_scope, rule_version)
                    DO UPDATE SET
                        configuration_name = EXCLUDED.configuration_name,
                        ruleset_id = EXCLUDED.ruleset_id,
                        effective_date = EXCLUDED.effective_date,
                        expiration_date = EXCLUDED.expiration_date,
                        approval_status = EXCLUDED.approval_status,
                        approving_authority = EXCLUDED.approving_authority,
                        source_reference = EXCLUDED.source_reference,
                        config_payload = EXCLUDED.config_payload,
                        is_active = EXCLUDED.is_active,
                        updated_by = EXCLUDED.updated_by,
                        approved_by = COALESCE(EXCLUDED.approved_by, tenant_rule_configurations.approved_by),
                        approved_at = COALESCE(EXCLUDED.approved_at, tenant_rule_configurations.approved_at),
                        rule_origin = EXCLUDED.rule_origin,
                        required_reviewer_role = EXCLUDED.required_reviewer_role,
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id, organization_id, agent_id, configuration_name, ruleset_id,
                              rule_version, effective_date, expiration_date, approval_status,
                              approving_authority, source_reference, environment_scope,
                              config_payload, is_active, created_by, updated_by,
                              approved_by, approved_at, created_at, updated_at,
                              rule_origin, required_reviewer_role
                    """,
                    (
                        config_id,
                        tenant_id,
                        agent_id,
                        configuration_name,
                        ruleset_id,
                        rule_version,
                        effective_date,
                        expiration_date,
                        approval_status,
                        approving_authority,
                        source_reference,
                        environment_scope,
                        json.dumps(config_payload),
                        bool(activate and approval_status == "APPROVED"),
                        actor_subject,
                        actor_subject,
                        approved_by,
                        approved_at,
                        normalized_origin,
                        normalized_reviewer_role,
                    ),
                )
                saved = _row_to_dict(cursor.fetchone())
                cursor.execute(
                    """
                    INSERT INTO rule_configuration_audit_events (
                        id, configuration_id, organization_id, agent_id, action,
                        rule_version, approval_status, approving_authority,
                        actor_subject, actor_role, details, rule_origin, required_reviewer_role
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                    """,
                    (
                        uuid4(),
                        UUID(saved["id"]),
                        tenant_id,
                        agent_id,
                        "ACTIVATE_APPROVED" if saved["is_active"] else f"SAVE_{approval_status}",
                        rule_version,
                        approval_status,
                        approving_authority,
                        actor_subject,
                        actor_role,
                        json.dumps({
                            "ruleset_id": ruleset_id,
                            "environment_scope": environment_scope,
                            "rule_origin": normalized_origin,
                        }),
                        normalized_origin,
                        normalized_reviewer_role,
                    ),
                )
                return saved
    finally:
        connection.close()


def approve_tenant_rule_configuration(
    organization_id: str,
    *,
    agent_id: str,
    rule_version: str,
    approving_authority: str,
    activate: bool,
    actor_subject: str,
    actor_role: str,
    environment_scope: str = "production",
) -> dict[str, Any]:
    if not approving_authority.strip():
        raise RuleConfigurationStateError("approving_authority is required for approval.")
    tenant_id = UUID(organization_id)
    connection = get_db_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT effective_date, expiration_date, rule_origin, required_reviewer_role
                    FROM tenant_rule_configurations
                    WHERE organization_id = %s
                      AND agent_id = %s
                      AND environment_scope = %s
                      AND rule_version = %s
                    LIMIT 1
                    """,
                    (tenant_id, agent_id, environment_scope, rule_version),
                )
                target_meta = cursor.fetchone()
                if target_meta is None:
                    raise RuleConfigurationNotFoundError(
                        f"Rule configuration {agent_id} version '{rule_version}' not found for tenant."
                    )
                target_eff, target_exp, target_origin, target_req_role = target_meta
                if (
                    str(target_origin or "PRODUCTION").upper() != "SYNTHETIC_DEMO"
                    and approving_authority.strip().upper().startswith("PENDING")
                ):
                    raise RuleConfigurationStateError(
                        "Approval requires an explicit named approving_authority, not a PENDING placeholder."
                    )
                if activate:
                    win_ok, _, win_reason = evaluate_effective_window(
                        effective_from=target_eff,
                        effective_to=target_exp,
                    )
                    if not win_ok:
                        raise RuleConfigurationStateError(
                            win_reason or "Cannot activate a rule configuration outside its active effective window."
                        )
                    cursor.execute(
                        """
                        UPDATE tenant_rule_configurations
                        SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP
                        WHERE organization_id = %s
                          AND agent_id = %s
                          AND environment_scope = %s
                          AND is_active = TRUE
                        """,
                        (tenant_id, agent_id, environment_scope),
                    )
                cursor.execute(
                    """
                    UPDATE tenant_rule_configurations
                    SET approval_status = 'APPROVED',
                        approving_authority = %s,
                        approved_by = %s,
                        approved_at = CURRENT_TIMESTAMP,
                        is_active = %s,
                        updated_by = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE organization_id = %s
                      AND agent_id = %s
                      AND environment_scope = %s
                      AND rule_version = %s
                    RETURNING id, organization_id, agent_id, configuration_name, ruleset_id,
                              rule_version, effective_date, expiration_date, approval_status,
                              approving_authority, source_reference, environment_scope,
                              config_payload, is_active, created_by, updated_by,
                              approved_by, approved_at, created_at, updated_at,
                              rule_origin, required_reviewer_role
                    """,
                    (
                        approving_authority.strip(),
                        actor_subject,
                        bool(activate),
                        actor_subject,
                        tenant_id,
                        agent_id,
                        environment_scope,
                        rule_version,
                    ),
                )
                row = cursor.fetchone()
                if row is None:
                    raise RuleConfigurationNotFoundError(
                        f"Rule configuration {agent_id} version '{rule_version}' not found for tenant."
                    )
                updated = _row_to_dict(row)
                cursor.execute(
                    """
                    INSERT INTO rule_configuration_audit_events (
                        id, configuration_id, organization_id, agent_id, action,
                        rule_version, approval_status, approving_authority,
                        actor_subject, actor_role, details, rule_origin, required_reviewer_role
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                    """,
                    (
                        uuid4(),
                        UUID(updated["id"]),
                        tenant_id,
                        agent_id,
                        "APPROVE_AND_ACTIVATE" if activate else "APPROVE",
                        rule_version,
                        "APPROVED",
                        approving_authority.strip(),
                        actor_subject,
                        actor_role,
                        json.dumps({
                            "environment_scope": environment_scope,
                            "rule_origin": updated["rule_origin"],
                        }),
                        updated["rule_origin"],
                        target_req_role,
                    ),
                )
                return updated
    finally:
        connection.close()


def list_rule_configuration_audit_events(
    organization_id: str,
    *,
    agent_id: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    tenant_id = UUID(organization_id)
    clauses = ["organization_id = %s"]
    params: list[Any] = [tenant_id]
    if agent_id:
        clauses.append("agent_id = %s")
        params.append(agent_id)
    params.append(limit)
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT id, configuration_id, organization_id, agent_id, action,
                       rule_version, approval_status, approving_authority,
                       actor_subject, actor_role, details, created_at,
                       rule_origin, required_reviewer_role
                FROM rule_configuration_audit_events
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC
                LIMIT %s
                """,
                tuple(params),
            )
            return [
                {
                    "id": str(row[0]),
                    "configuration_id": str(row[1]),
                    "organization_id": str(row[2]),
                    "agent_id": row[3],
                    "action": row[4],
                    "rule_version": row[5],
                    "approval_status": row[6],
                    "approving_authority": row[7],
                    "actor_subject": row[8],
                    "actor_role": row[9],
                    "details": dict(row[10] or {}),
                    "created_at": row[11].isoformat() if isinstance(row[11], datetime) else None,
                    "rule_origin": row[12] if len(row) > 12 and row[12] else "PRODUCTION",
                    "required_reviewer_role": row[13] if len(row) > 13 else None,
                }
                for row in cursor.fetchall()
            ]
    finally:
        connection.close()
