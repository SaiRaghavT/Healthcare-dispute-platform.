"""Tenant-scoped RBAC-protected API for Pre-IDR Business & Regulatory Rule Configurations."""

from __future__ import annotations

import logging
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg2 import Error as PsycopgError
from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)
from backend.app.modules.payer_preidr.repositories import rule_configuration_repository
from backend.app.modules.payer_preidr.repositories.rule_configuration_repository import (
    RuleConfigurationNotFoundError,
    RuleConfigurationStateError,
)
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    CONFIGURABLE_AGENT_IDS,
    RuleOriginType,
    get_configuration_inventory,
    get_rule_template,
    get_rule_templates,
    get_synthetic_demo_onboarding_bundle,
    parse_iso_date_strict,
    validate_agent_configuration_payload,
)


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/payer-crm/rule-configurations", tags=["Rule Configurations"])


class RuleConfigurationSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration_name: str | None = Field(default=None, min_length=1, max_length=256)
    approval_status: Literal["DRAFT", "PENDING_APPROVAL", "APPROVED", "REVOKED"] = "PENDING_APPROVAL"
    approving_authority: str | None = Field(default=None, max_length=256)
    rule_origin: RuleOriginType = "PRODUCTION"
    required_reviewer_role: str | None = Field(default=None, min_length=1, max_length=128)
    environment_scope: str = Field(default_factory=lambda: os.getenv("APP_ENV", "production") or "production", min_length=1, max_length=64)
    activate: bool = False
    config_payload: dict[str, Any]


class SyntheticDemoOnboardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment_scope: str = Field(default_factory=lambda: os.getenv("APP_ENV", "production") or "production", min_length=1, max_length=64)
    activate: bool = True
    agent_ids: list[str] | None = None


class RuleConfigurationValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(min_length=1, max_length=16)
    config_payload: dict[str, Any]
    as_of_date: str | None = None


class RuleConfigurationApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_version: str = Field(min_length=1, max_length=128)
    approving_authority: str = Field(min_length=2, max_length=256)
    environment_scope: str = Field(default_factory=lambda: os.getenv("APP_ENV", "production") or "production", min_length=1, max_length=64)
    activate: bool = True


def _validate_agent_id(agent_id: str) -> str:
    norm = agent_id.strip().upper()
    if norm not in CONFIGURABLE_AGENT_IDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported configurable agent_id '{agent_id}'. Expected one of {CONFIGURABLE_AGENT_IDS}.",
        )
    return norm


@router.get("")
def get_rule_configuration_overview(
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """Return tenant-scoped configuration inventory, templates, and governance audit log."""
    org_id = str(actor.organization_id)
    try:
        db_records = rule_configuration_repository.list_tenant_rule_configurations(org_id)
        audit_events = rule_configuration_repository.list_rule_configuration_audit_events(org_id)
    except (PsycopgError, RuntimeError, ValueError) as exc:
        logger.warning("Rule configuration overview DB error=%s", type(exc).__name__)
        db_records = []
        audit_events = []

    inventory = get_configuration_inventory(organization_id=org_id, db_records=db_records)
    return {
        "inventory": inventory,
        "templates": get_rule_templates(),
        "auditEvents": audit_events,
    }


@router.get("/templates")
def list_rule_configuration_templates(
    agent_id: str | None = Query(default=None),
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """Return validated documented rule configuration templates."""
    del actor
    if agent_id:
        norm = _validate_agent_id(agent_id)
        return {"templates": [get_rule_template(norm)]}
    return {"templates": get_rule_templates()}


@router.post("/validate")
def validate_rule_configuration(
    payload: RuleConfigurationValidateRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.WORKFLOW_READ)),
) -> dict[str, Any]:
    """Validate a candidate rule configuration payload without persisting."""
    del actor
    norm = _validate_agent_id(payload.agent_id)
    as_of = parse_iso_date_strict(payload.as_of_date) if payload.as_of_date else None
    if payload.as_of_date and as_of is None:
        raise HTTPException(status_code=400, detail="as_of_date must be a valid ISO date (YYYY-MM-DD).")
    try:
        return validate_agent_configuration_payload(norm, payload.config_payload, as_of=as_of)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{agent_id}")
def save_tenant_rule_configuration(
    agent_id: str,
    payload: RuleConfigurationSaveRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.TENANT_ADMIN)),
) -> dict[str, Any]:
    """Save or update a tenant-scoped agent rule configuration (Administrator only)."""
    norm = _validate_agent_id(agent_id)
    merged_payload = {
        **payload.config_payload,
        "approval_status": (
            payload.approval_status.lower()
            if norm in ("PY-11", "PY-12", "PY-13", "PY-15", "PY-16")
            else payload.approval_status
        ),
        "rule_origin": payload.rule_origin,
    }
    if payload.required_reviewer_role:
        merged_payload["required_reviewer_role"] = payload.required_reviewer_role
    if payload.configuration_name:
        merged_payload["configuration_name"] = payload.configuration_name
    if payload.approving_authority:
        merged_payload["approving_authority"] = payload.approving_authority

    try:
        validated = validate_agent_configuration_payload(norm, merged_payload)
        if payload.activate and not validated["effective_window_active"]:
            raise ValueError(
                validated.get("window_reason")
                or "Cannot activate a rule configuration outside its active effective window."
            )
        eff_date = parse_iso_date_strict(validated["effective_date"])
        if eff_date is None:
            raise ValueError("Validated effective_date is invalid.")
        exp_date = parse_iso_date_strict(validated.get("expiration_date"))
        saved = rule_configuration_repository.upsert_tenant_rule_configuration(
            str(actor.organization_id),
            agent_id=norm,
            configuration_name=payload.configuration_name or validated["configuration_name"],
            ruleset_id=validated["ruleset_id"],
            rule_version=validated["rule_version"],
            effective_date=eff_date,
            expiration_date=exp_date,
            approval_status=payload.approval_status,
            approving_authority=payload.approving_authority or validated.get("approving_authority"),
            source_reference=validated["source_reference"],
            environment_scope=payload.environment_scope,
            config_payload=validated["validated_payload"],
            activate=payload.activate,
            actor_subject=actor.subject,
            actor_role=actor.role.value,
            rule_origin=payload.rule_origin,
            required_reviewer_role=validated["required_reviewer_role"],
        )
        return {"configuration": saved, "validation": validated}
    except (RuleConfigurationStateError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (PsycopgError, RuntimeError) as exc:
        logger.warning("Failed saving rule configuration agent=%s error=%s", norm, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Rule configuration repository is unavailable.") from None


@router.post("/onboarding/demo-bundle")
def onboard_synthetic_demo_bundle(
    payload: SyntheticDemoOnboardRequest | None = None,
    actor: AuthenticatedActor = Depends(require_permission(Permission.TENANT_ADMIN)),
) -> dict[str, Any]:
    """Stage, validate, and activate clearly marked SYNTHETIC_DEMO rules for PY-05..PY-16 (Administrator only)."""
    req = payload or SyntheticDemoOnboardRequest()
    bundle = get_synthetic_demo_onboarding_bundle()
    selected_ids = (
        {aid.strip().upper() for aid in req.agent_ids if aid and aid.strip()}
        if req.agent_ids
        else None
    )
    saved_configs: list[dict[str, Any]] = []
    try:
        for entry in bundle["entries"]:
            aid = entry["agent_id"]
            if selected_ids is not None and aid not in selected_ids:
                continue
            entry_payload = {**entry["payload"], "rule_origin": "SYNTHETIC_DEMO"}
            validated = validate_agent_configuration_payload(aid, entry_payload)
            eff_date = parse_iso_date_strict(validated["effective_date"])
            if eff_date is None:
                raise ValueError(f"Invalid demo bundle effective_date for {aid}.")
            exp_date = parse_iso_date_strict(validated.get("expiration_date"))
            saved = rule_configuration_repository.upsert_tenant_rule_configuration(
                str(actor.organization_id),
                agent_id=aid,
                configuration_name=validated["configuration_name"],
                ruleset_id=validated["ruleset_id"],
                rule_version=validated["rule_version"],
                effective_date=eff_date,
                expiration_date=exp_date,
                approval_status="APPROVED",
                approving_authority=bundle["approving_authority"],
                source_reference=validated["source_reference"],
                environment_scope=req.environment_scope,
                config_payload=validated["validated_payload"],
                activate=req.activate,
                actor_subject=actor.subject,
                actor_role=actor.role.value,
                rule_origin="SYNTHETIC_DEMO",
                required_reviewer_role=entry["required_reviewer_role"],
            )
            saved_configs.append(saved)
        return {
            "bundle_id": bundle["bundle_id"],
            "rule_origin": "SYNTHETIC_DEMO",
            "notice": bundle["notice"],
            "activated_count": len(saved_configs),
            "configurations": saved_configs,
        }
    except (RuleConfigurationStateError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (PsycopgError, RuntimeError) as exc:
        logger.warning("Failed onboarding synthetic demo bundle error=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Rule configuration repository is unavailable.") from None


@router.post("/{agent_id}/approve")
def approve_tenant_rule_configuration_endpoint(
    agent_id: str,
    payload: RuleConfigurationApproveRequest,
    actor: AuthenticatedActor = Depends(require_permission(Permission.TENANT_ADMIN)),
) -> dict[str, Any]:
    """Approve and optionally activate a staged tenant rule configuration (Administrator only)."""
    norm = _validate_agent_id(agent_id)
    try:
        updated = rule_configuration_repository.approve_tenant_rule_configuration(
            str(actor.organization_id),
            agent_id=norm,
            rule_version=payload.rule_version,
            approving_authority=payload.approving_authority,
            activate=payload.activate,
            actor_subject=actor.subject,
            actor_role=actor.role.value,
            environment_scope=payload.environment_scope,
        )
        return {"configuration": updated}
    except RuleConfigurationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except RuleConfigurationStateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (PsycopgError, RuntimeError) as exc:
        logger.warning("Failed approving rule configuration agent=%s error=%s", norm, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Rule configuration repository is unavailable.") from None
