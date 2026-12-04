"""Unified Business and Regulatory Rule Configuration Templates, Validation, and Inventory.

Covers PY-07, PY-08, PY-11, PY-12, PY-13, PY-15, and PY-16 without fabricating
unsupported regulatory deadlines, Federal IDR criteria, financial thresholds, or limits.
Any rule without verified regulatory or business approval carries PENDING_APPROVAL and
forces safe human-review execution behavior.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


RuleConfigApprovalStatus = Literal["APPROVED", "PENDING_APPROVAL", "DRAFT", "REVOKED"]
RuleOriginType = Literal["PRODUCTION", "SYNTHETIC_DEMO"]
RuleConfigurationStatus = Literal[
    "CONFIGURED",
    "UNCONFIGURED",
    "PENDING_APPROVAL",
    "EXPIRED",
    "NOT_YET_EFFECTIVE",
    "INVALID",
    "CONFLICT",
]
ConfigurableAgentId = Literal[
    "PY-05",
    "PY-06",
    "PY-07",
    "PY-08",
    "PY-09",
    "PY-11",
    "PY-12",
    "PY-13",
    "PY-15",
    "PY-16",
]

CONFIGURABLE_AGENT_IDS: tuple[str, ...] = (
    "PY-05",
    "PY-06",
    "PY-07",
    "PY-08",
    "PY-09",
    "PY-11",
    "PY-12",
    "PY-13",
    "PY-15",
    "PY-16",
)

REQUIRED_REVIEWER_ROLES: dict[str, str] = {
    "PY-05": "COMPLIANCE_AND_ACTUARIAL",
    "PY-06": "FINANCE_AND_OPERATIONS",
    "PY-07": "LEGAL_AND_COMPLIANCE",
    "PY-08": "LEGAL_AND_COMPLIANCE",
    "PY-09": "OPERATIONS_AND_COMPLIANCE",
    "PY-11": "LEGAL_AND_OPERATIONS",
    "PY-12": "FINANCE_AND_COMPLIANCE",
    "PY-13": "OPERATIONS_AND_COMPLIANCE",
    "PY-15": "FINANCE_AND_LEGAL",
    "PY-16": "COMPLIANCE_AND_LEGAL",
}

_GOVERNANCE_META_KEYS = frozenset(
    {
        "ruleset_id",
        "ruleset_version",
        "configuration_name",
        "effective_date",
        "expiration_date",
        "approval_status",
        "approving_authority",
        "source_reference",
        "rule_origin",
        "required_reviewer_role",
        "tenant_id",
        "environment_scope",
        "_legacy_env_configured",
    }
)


class RuleTemplateMetadata(BaseModel):
    """Documented, validated configuration template metadata for an agent."""

    model_config = ConfigDict(extra="forbid")

    agent_id: ConfigurableAgentId
    agent_name: str
    configuration_name: str
    configuration_version: str
    effective_date: str
    expiration_date: str | None = None
    source_reference: str
    approval_status: RuleConfigApprovalStatus = "PENDING_APPROVAL"
    approving_authority: str
    rule_origin: RuleOriginType = "PRODUCTION"
    required_reviewer_role: str = "COMPLIANCE"
    scope: str = "TENANT_OR_ENVIRONMENT"
    environment_scope: str = "production"
    env_var: str
    payload_key: str
    required_fields: list[str]
    validation_rules: list[str]
    pending_approval_items: list[str]
    template_payload: dict[str, Any]


class AgentConfigurationGovernance(BaseModel):
    """Standardized rule governance telemetry exposed on agent outputs and CRM views."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str
    configuration_status: RuleConfigurationStatus
    configuration_name: str | None = None
    rule_id: str | None = None
    rule_version: str | None = None
    ruleset_version: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    approval_status: str = "UNCONFIGURED"
    approving_authority: str | None = None
    rule_origin: RuleOriginType = "PRODUCTION"
    required_reviewer_role: str | None = None
    source_reference: str | None = None
    scope: str = "UNCONFIGURED"
    tenant_id: str | None = None
    environment: str = "production"
    validation_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PY05RuleConfigPayload(BaseModel):
    """Strict tenant onboarding schema for PY-05 QPA Validation."""

    model_config = ConfigDict(extra="forbid")

    ruleset_id: str = "PY05-QPA-CUSTOM"
    ruleset_version: str = "2026.1"
    configuration_name: str | None = None
    effective_date: str = "2026-01-01"
    expiration_date: str | None = None
    approval_status: str = "PENDING_APPROVAL"
    approving_authority: str | None = None
    rule_origin: RuleOriginType = "PRODUCTION"
    required_reviewer_role: str = "COMPLIANCE_AND_ACTUARIAL"
    source_reference: str = "45 CFR § 149.140"
    tolerance: str | int | float | Decimal = "0.01"
    approved_methodologies: dict[str, dict[str, Any]] = Field(default_factory=dict)
    tenant_id: str | None = None
    environment_scope: str | None = None


class PY06RuleConfigPayload(BaseModel):
    """Strict tenant onboarding schema for PY-06 Payment Validation."""

    model_config = ConfigDict(extra="forbid")

    ruleset_id: str = "PY06-PAY-CUSTOM"
    ruleset_version: str = "2026.1"
    configuration_name: str | None = None
    effective_date: str = "2026-01-01"
    expiration_date: str | None = None
    approval_status: str = "PENDING_APPROVAL"
    approving_authority: str | None = None
    rule_origin: RuleOriginType = "PRODUCTION"
    required_reviewer_role: str = "FINANCE_AND_OPERATIONS"
    source_reference: str = "Internal Payer Payment Integrity Policy"
    comparison_tolerance: str | int | float | Decimal = "0.01"
    paid_must_not_exceed_allowed: bool | None = None
    interpret_reason_codes: bool | None = False
    tenant_id: str | None = None
    environment_scope: str | None = None


class PY09RuleConfigPayload(BaseModel):
    """Strict tenant onboarding schema for PY-09 Evidence Readiness."""

    model_config = ConfigDict(extra="forbid")

    ruleset_id: str = "PY09-EVIDENCE-CUSTOM"
    ruleset_version: str = "2026.1"
    configuration_name: str | None = None
    effective_date: str = "2026-01-01"
    expiration_date: str | None = None
    approval_status: str = "PENDING_APPROVAL"
    approving_authority: str | None = None
    rule_origin: RuleOriginType = "PRODUCTION"
    required_reviewer_role: str = "OPERATIONS_AND_COMPLIANCE"
    source_reference: str = "Internal Pre-IDR Evidence Readiness Policy"
    evidence_rules: dict[str, list[str]] = Field(default_factory=dict)
    tenant_id: str | None = None
    environment_scope: str | None = None


def normalize_approval_status(value: Any, *, default: str = "PENDING_APPROVAL") -> str:
    if not isinstance(value, str) or not value.strip():
        return default
    norm = value.strip().upper().replace("-", "_").replace(" ", "_")
    mapping = {
        "APPROVED": "APPROVED",
        "PENDING_APPROVAL": "PENDING_APPROVAL",
        "PENDING": "PENDING_APPROVAL",
        "DRAFT": "DRAFT",
        "REVOKED": "REVOKED",
    }
    return mapping.get(norm, norm)


def parse_iso_date_strict(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()[:10]
    try:
        parsed = date.fromisoformat(raw)
        return parsed if parsed.isoformat() == raw else None
    except ValueError:
        return None


def evaluate_effective_window(
    *,
    effective_from: date | str | None,
    effective_to: date | str | None,
    as_of: date | None = None,
) -> tuple[bool, str | None, str | None]:
    """Check whether a configuration effective window is active on as_of date.

    Returns (is_active, status_override, reason).
    """
    ref_date = as_of or datetime.now(timezone.utc).date()
    start_d = parse_iso_date_strict(effective_from)
    end_d = parse_iso_date_strict(effective_to)

    if effective_from is not None and start_d is None:
        return False, "INVALID", f"Invalid effective_date '{effective_from}'."
    if effective_to is not None and end_d is None:
        return False, "INVALID", f"Invalid expiration_date '{effective_to}'."
    if start_d is not None and end_d is not None and end_d < start_d:
        return False, "INVALID", f"expiration_date ({end_d.isoformat()}) precedes effective_date ({start_d.isoformat()})."
    if start_d is not None and ref_date < start_d:
        return False, "NOT_YET_EFFECTIVE", f"Configuration effective_date {start_d.isoformat()} is in the future relative to {ref_date.isoformat()}."
    if end_d is not None and ref_date > end_d:
        return False, "EXPIRED", f"Configuration expired on {end_d.isoformat()} relative to {ref_date.isoformat()}."
    return True, None, None


_RULE_TEMPLATES: dict[str, RuleTemplateMetadata] = {
    "PY-05": RuleTemplateMetadata(
        agent_id="PY-05",
        agent_name="QPA Validation",
        configuration_name="Qualifying Payment Amount (QPA) Methodology & Tolerance Policy Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="45 CFR § 149.140 Qualifying Payment Amount Methodology (pending Compliance & Actuarial sign-off)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_COMPLIANCE_AND_ACTUARIAL_APPROVAL",
        rule_origin="PRODUCTION",
        required_reviewer_role="COMPLIANCE_AND_ACTUARIAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_QPA_RULES_JSON",
        payload_key="qpa_rules",
        required_fields=[
            "ruleset_id",
            "ruleset_version",
            "effective_date",
            "approval_status",
            "approving_authority",
            "source_reference",
            "tolerance",
            "approved_methodologies",
        ],
        validation_rules=[
            "Strict PY05RuleConfig validation with extra='forbid'",
            "tolerance must be a finite non-negative Decimal amount",
            "Only APPROVED methodologies within effective_date..expiration_date perform independent QPA verification",
        ],
        pending_approval_items=[
            "Actuarial/Compliance-approved 2019 median contracted rate indexing and eligible database sources",
            "Approved service-specific fee schedule percentages and rounding tolerances",
        ],
        template_payload={
            "ruleset_id": "PY05-QPA-TEMPLATE",
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Qualifying Payment Amount (QPA) Methodology & Tolerance Policy Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_COMPLIANCE_AND_ACTUARIAL_APPROVAL",
            "rule_origin": "PRODUCTION",
            "required_reviewer_role": "COMPLIANCE_AND_ACTUARIAL",
            "source_reference": "45 CFR § 149.140 (locator only — pending Actuarial/Compliance approval)",
            "tolerance": "0.01",
            "approved_methodologies": {},
        },
    ),
    "PY-06": RuleTemplateMetadata(
        agent_id="PY-06",
        agent_name="Payment Validation",
        configuration_name="Payer Claim-Level Payment & CARC/RARC Policy Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="Internal Payer Payment Integrity & X12 CARC/RARC Policy (pending Finance/Operations approval)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_FINANCE_AND_OPERATIONS_APPROVAL",
        rule_origin="PRODUCTION",
        required_reviewer_role="FINANCE_AND_OPERATIONS",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_PAYMENT_RULES_JSON",
        payload_key="payment_rules",
        required_fields=[
            "ruleset_id",
            "ruleset_version",
            "effective_date",
            "approval_status",
            "approving_authority",
            "source_reference",
            "comparison_tolerance",
            "paid_must_not_exceed_allowed",
            "interpret_reason_codes",
        ],
        validation_rules=[
            "Strict PY06RuleConfig validation with extra='forbid'",
            "comparison_tolerance must be finite and non-negative",
            "paid_must_not_exceed_allowed and interpret_reason_codes require explicit Finance/Ops approval",
        ],
        pending_approval_items=[
            "Approved payment comparison tolerance and paid_must_not_exceed_allowed policy flag",
            "Authorization to interpret X12 CARC/RARC codes automatically",
        ],
        template_payload={
            "ruleset_id": "PY06-PAY-TEMPLATE",
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Payer Claim-Level Payment & CARC/RARC Policy Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_FINANCE_AND_OPERATIONS_APPROVAL",
            "rule_origin": "PRODUCTION",
            "required_reviewer_role": "FINANCE_AND_OPERATIONS",
            "source_reference": "Internal Payment Integrity Charter (pending Finance/Ops sign-off)",
            "comparison_tolerance": "0.01",
            "paid_must_not_exceed_allowed": None,
            "interpret_reason_codes": False,
        },
    ),
    "PY-07": RuleTemplateMetadata(
        agent_id="PY-07",
        agent_name="Eligibility & Pathway",
        configuration_name="Federal IDR & Alternative Pathway Eligibility Policy Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="42 U.S.C. § 300gg-111; 45 CFR § 149.510 (authoritative source locators pending counsel sign-off)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_LEGAL_AND_COMPLIANCE_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_ELIGIBILITY_RULES_JSON",
        payload_key="eligibility_rules",
        required_fields=[
            "ruleset_id",
            "ruleset_version",
            "effective_date",
            "source_description",
            "approval_status",
            "approving_authority",
            "federal_idr.rule_id",
            "federal_idr.rule_version",
            "federal_idr.effective_date",
            "federal_idr.authoritative_source",
            "federal_idr.eligible_dispute_types",
            "federal_idr.eligible_plan_types",
        ],
        validation_rules=[
            "extra='forbid' strict Pydantic validation via EligibilityRuleSet",
            "effective_date and optional expiration_date must be valid ISO dates (expiration_date >= effective_date)",
            "Only approval_status == 'APPROVED' (with approving_authority) executes automatically; PENDING_APPROVAL yields UNABLE_TO_DETERMINE",
            "Empty or unconfigured rulesets never infer statutory Federal IDR eligibility",
        ],
        pending_approval_items=[
            "Approved eligible_dispute_types and eligible_plan_types list per payer/jurisdiction",
            "Approved min_service_date and exclusion criteria validated by Compliance Counsel",
            "State All-Payer Model / alternative pathway jurisdiction mapping",
        ],
        template_payload={
            "ruleset_id": "PY07-FED-IDR-TEMPLATE",
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Federal IDR & Alternative Pathway Eligibility Policy Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "provenance": "CONFIGURED",
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_LEGAL_AND_COMPLIANCE_APPROVAL",
            "source_description": "42 U.S.C. § 300gg-111; 45 CFR § 149.510 — awaiting legal/compliance sign-off",
            "federal_idr": {
                "rule_id": "FED-IDR-TEMPLATE-01",
                "rule_version": "2026.1-TEMPLATE",
                "effective_date": "2026-01-01",
                "authoritative_source": "42 U.S.C. § 300gg-111; 45 CFR § 149.510 (locator only — pending approval)",
                "eligible_dispute_types": ["PAYMENT_DISAGREEMENT"],
                "eligible_plan_types": ["ERISA_SELF_FUNDED"],
                "excluded_plan_types": ["MEDICARE", "MEDICAID"],
                "excluded_service_categories": [],
                "min_service_date": None,
                "require_non_zero_dispute_amount": True,
            },
            "alternative_pathways": [],
        },
    ),
    "PY-08": RuleTemplateMetadata(
        agent_id="PY-08",
        agent_name="Deadlines & Compliance",
        configuration_name="Statutory & Operational Compliance Deadlines Policy Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="42 U.S.C. § 300gg-111(c)(1)-(2); 45 CFR § 149.510(b) (pending compliance sign-off)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_LEGAL_AND_COMPLIANCE_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_DEADLINE_RULES_JSON",
        payload_key="deadline_rules",
        required_fields=[
            "ruleset_id",
            "ruleset_version",
            "effective_date",
            "source_description",
            "approval_status",
            "approving_authority",
            "timezone",
            "rules[].rule_id",
            "rules[].deadline_name",
            "rules[].stage",
            "rules[].pathways",
            "rules[].trigger_field",
            "rules[].calculation_method",
            "rules[].offset_days",
            "rules[].authoritative_source",
        ],
        validation_rules=[
            "extra='forbid' strict validation via DeadlineRuleSet",
            "Valid IANA or explicit UTC offset timezone required; holidays must be ISO dates",
            "weekend_days integers in 0..6 and may not exclude all 7 days",
            "Only APPROVED rulesets within effective_date..expiration_date compute automated deadlines",
        ],
        pending_approval_items=[
            "Approved statutory open-negotiation and IDR initiation day offsets & business-day calendars",
            "Tenant/state holiday calendar and due_soon_threshold_days alert windows",
        ],
        template_payload={
            "ruleset_id": "PY08-DEADLINE-TEMPLATE",
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Statutory & Operational Compliance Deadlines Policy Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "provenance": "CONFIGURED",
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_LEGAL_AND_COMPLIANCE_APPROVAL",
            "source_description": "42 U.S.C. § 300gg-111; 45 CFR § 149.510 — statutory day counts await legal/compliance approval",
            "timezone": "America/New_York",
            "holidays": [],
            "weekend_days": [5, 6],
            "default_due_soon_days": 5,
            "rules": [
                {
                    "rule_id": "DL-TEMPLATE-OPEN-NEG",
                    "deadline_name": "Open Negotiation Window (Template — Awaiting Approved Offset)",
                    "stage": "OPEN_NEGOTIATION",
                    "pathways": ["FEDERAL_IDR"],
                    "trigger_event": "OPEN_NEGOTIATION_INITIATED",
                    "trigger_field": "open_negotiation_initiated_at",
                    "calculation_method": "BUSINESS_DAYS",
                    "offset_days": 0,
                    "due_soon_threshold_days": 5,
                    "completion_event": "NEGOTIATION_CLOSED",
                    "effective_date": "2026-01-01",
                    "rule_version": "2026.1-TEMPLATE",
                    "authoritative_source": "45 CFR § 149.510(b)(1) (locator only — offset_days=0 placeholder pending approval)",
                }
            ],
        },
    ),
    "PY-09": RuleTemplateMetadata(
        agent_id="PY-09",
        agent_name="Evidence Readiness",
        configuration_name="Claim-Type Evidence Checklist & Supporting Document Policy Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="Internal Pre-IDR Documentation Standards (pending Operations/Compliance approval)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_OPERATIONS_AND_COMPLIANCE_APPROVAL",
        rule_origin="PRODUCTION",
        required_reviewer_role="OPERATIONS_AND_COMPLIANCE",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_EVIDENCE_RULES_JSON",
        payload_key="evidence_rules",
        required_fields=[
            "ruleset_id",
            "ruleset_version",
            "effective_date",
            "approval_status",
            "approving_authority",
            "source_reference",
            "evidence_rules",
        ],
        validation_rules=[
            "Strict PY09RuleConfig validation with extra='forbid'",
            "evidence_rules must map claim_type keys to non-empty document type lists",
        ],
        pending_approval_items=[
            "Approved mandatory evidence checklist by claim_type (professional, institutional, emergency, etc.)",
            "Exception handling policy for missing supplemental clinical records",
        ],
        template_payload={
            "ruleset_id": "PY09-EVIDENCE-TEMPLATE",
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Claim-Type Evidence Checklist & Supporting Document Policy Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_OPERATIONS_AND_COMPLIANCE_APPROVAL",
            "rule_origin": "PRODUCTION",
            "required_reviewer_role": "OPERATIONS_AND_COMPLIANCE",
            "source_reference": "Pre-IDR Evidence Readiness Policy (pending Ops/Compliance approval)",
            "evidence_rules": {
                "professional": ["EOB"],
                "institutional": ["EOB", "CLAIM_FORM"],
                "*": ["EOB"],
            },
        },
    ),
    "PY-11": RuleTemplateMetadata(
        agent_id="PY-11",
        agent_name="Batching Intelligence",
        configuration_name="Federal IDR & Payer Claim Batching Governance Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="42 U.S.C. § 300gg-111(c)(3); 45 CFR § 149.510(c)(3)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_LEGAL_AND_OPERATIONS_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_PY11_CONFIG_JSON",
        payload_key="batching_config",
        required_fields=[
            "ruleset_version",
            "rules[].rule_id",
            "rules[].rule_version",
            "rules[].approval_status",
            "rules[].source_reference",
            "rules[].source_pinpoint",
            "rules[].effective_from",
            "rules[].grouping_criteria",
            "rules[].owner",
            "rules[].approver",
        ],
        validation_rules=[
            "Strict BatchingConfig validation with extra='forbid'",
            "Approved production rules require owner, approver, source_pinpoint, and effective_from",
            "max_line_count >= min_line_count and effective_to >= effective_from",
            "Rules with approval_status != 'approved' or enabled=False never execute",
        ],
        pending_approval_items=[
            "Counsel-approved 45 CFR § 149.510(c)(3) batching period/service-code compatibility criteria",
            "Minimum/maximum batched item line limits and duplicate handling policy",
        ],
        template_payload={
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Federal IDR & Payer Claim Batching Governance Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_LEGAL_AND_OPERATIONS_APPROVAL",
            "allow_test_fixtures": False,
            "rules": [
                {
                    "rule_id": "PY11-BATCH-TEMPLATE-01",
                    "name": "Same-Provider Same-Service-Code Batching Template",
                    "description": "Unapproved template awaiting counsel pinpoint verification.",
                    "rule_version": "2026.1-TEMPLATE",
                    "approval_status": "pending_approval",
                    "enabled": False,
                    "fixture_only": False,
                    "source_reference": "45 CFR § 149.510(c)(3)",
                    "source_pinpoint": "45 CFR § 149.510(c)(3)(i) (pending legal verification)",
                    "effective_from": "2026-01-01",
                    "effective_to": None,
                    "grouping_criteria": [
                        {"field": "provider_id", "mode": "must_match"},
                        {"field": "service_code", "mode": "must_match"},
                    ],
                    "min_line_count": 1,
                    "max_line_count": 100,
                    "owner": "Pending Rules Owner",
                    "approver": None,
                }
            ],
        },
    ),
    "PY-12": RuleTemplateMetadata(
        agent_id="PY-12",
        agent_name="Financial Exposure",
        configuration_name="Payer Financial Exposure & Fee Assumption Governance Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="PIDR-P-FR-027..031; CMS Federal IDR administrative & IDRE fee schedule (pending annual sign-off)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_FINANCE_AND_COMPLIANCE_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_PY12_CONFIG_JSON",
        payload_key="financial_config",
        required_fields=[
            "ruleset_version",
            "decimal_places",
            "rules[].rule_id",
            "rules[].rule_version",
            "rules[].currency",
            "rules[].approval_status",
            "rules[].source_reference",
            "rules[].effective_from",
        ],
        validation_rules=[
            "Strict Decimal-only PY12Config validation with extra='forbid'",
            "Three-letter ISO currency code required; amounts and rates must be finite and nonnegative",
            "Only active APPROVED rules within effective_from..effective_to apply",
        ],
        pending_approval_items=[
            "Approved annual Federal IDR administrative fee and certified IDRE fee schedule per plan year",
            "Approved operating/legal cost schedule and interest/penalty rule authorization",
        ],
        template_payload={
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Payer Financial Exposure & Fee Assumption Governance Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_FINANCE_AND_COMPLIANCE_APPROVAL",
            "allow_test_fixtures": False,
            "decimal_places": 2,
            "rules": [
                {
                    "rule_id": "PY12-FEE-TEMPLATE-01",
                    "rule_version": "2026.1-TEMPLATE",
                    "name": "IDR Administrative Fee Template (Amount Pending Finance Approval)",
                    "amount": None,
                    "annual_rate": None,
                    "currency": "USD",
                    "effective_from": "2026-01-01",
                    "effective_to": None,
                    "approval_status": "pending_approval",
                    "enabled": False,
                    "source_reference": "CMS Federal IDR Fee Guidance (pending Finance approval)",
                    "fixture_only": False,
                }
            ],
        },
    ),
    "PY-13": RuleTemplateMetadata(
        agent_id="PY-13",
        agent_name="Dispute Triage & Prioritization",
        configuration_name="Payer Dispute Triage Scoring & Escalation Policy Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="Payer Pre-IDR Operational Triage Policy Standard (pending Operations/Compliance approval)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_OPERATIONS_AND_COMPLIANCE_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_PY13_CONFIG_JSON",
        payload_key="triage_config",
        required_fields=[
            "ruleset_version",
            "rules[].rule_id",
            "rules[].rule_version",
            "rules[].approval_status",
            "rules[].source_reference",
            "rules[].source_pinpoint",
            "rules[].effective_from",
            "rules[].owner",
            "rules[].approver",
            "rules[].weights",
            "rules[].category_scores",
            "rules[].priority_thresholds",
        ],
        validation_rules=[
            "Priority thresholds must define CRITICAL >= HIGH >= MEDIUM >= LOW within 0..100",
            "Category scores in 0..100; weights finite nonnegative Decimal with positive total",
            "Approved production rules require owner, approver, effective_from, and source_pinpoint",
        ],
        pending_approval_items=[
            "Approved dimension weights, financial_medium_threshold, financial_high_threshold, and priority thresholds",
            "Approved escalation_categories per dimension",
        ],
        template_payload={
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Payer Dispute Triage Scoring & Escalation Policy Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_OPERATIONS_AND_COMPLIANCE_APPROVAL",
            "allow_test_fixtures": False,
            "rules": [
                {
                    "rule_id": "PY13-TRIAGE-TEMPLATE-01",
                    "rule_version": "2026.1-TEMPLATE",
                    "name": "Standard Pre-IDR Triage Policy Template",
                    "approval_status": "pending_approval",
                    "enabled": False,
                    "fixture_only": False,
                    "source_reference": "Internal Payer Pre-IDR Triage Charter (pending approval)",
                    "source_pinpoint": "Section 4.1 (pending sign-off)",
                    "effective_from": "2026-01-01",
                    "effective_to": None,
                    "owner": "Pending Operations Owner",
                    "approver": None,
                    "weights": {"deadline_urgency": "1"},
                    "category_scores": {"deadline_urgency": {"overdue": 100, "due": 80, "on_track": 20, "unknown": 50}},
                    "priority_thresholds": {"CRITICAL": 90, "HIGH": 70, "MEDIUM": 40, "LOW": 0},
                    "escalation_categories": {"deadline_urgency": ["overdue"]},
                    "critical_evidence_gap_escalation": True,
                }
            ],
        },
    ),
    "PY-15": RuleTemplateMetadata(
        agent_id="PY-15",
        agent_name="Negotiation Strategy",
        configuration_name="Pre-IDR Negotiation Strategy, Offer Authority & Concession Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="PIDR-P-FR-027..031; Payer Financial Authority Charter (pending Finance/Legal approval)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_FINANCE_AND_LEGAL_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_PY15_CONFIG_JSON",
        payload_key="negotiation_config",
        required_fields=[
            "ruleset_version",
            "negotiation_rules[].rule_id",
            "offer_range_rules[].financial_authority",
            "concession_rules[].financial_authority",
        ],
        validation_rules=[
            "Strict Decimal-only PY15Config validation with extra='forbid'",
            "FinancialAuthority with approval_status='approved' requires approved_by, approved_at, effective_from",
            "Offer/concession amounts capped by explicit approved FinancialAuthority and PY-12 exposure",
        ],
        pending_approval_items=[
            "Approved maximum_offer_amount and FinancialAuthority sign-off (Finance VP / Legal)",
            "Approved strategy condition mappings and concession ceilings",
        ],
        template_payload={
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Pre-IDR Negotiation Strategy, Offer Authority & Concession Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_FINANCE_AND_LEGAL_APPROVAL",
            "allow_test_fixtures": False,
            "negotiation_rules": [
                {
                    "rule_id": "PY15-NEG-TEMPLATE-01",
                    "name": "Eligible Open-Negotiation Template Rule",
                    "rule_version": "2026.1-TEMPLATE",
                    "enabled": False,
                    "approval_status": "pending_approval",
                    "fixture_only": False,
                    "effective_from": "2026-01-01",
                    "effective_to": None,
                    "source_reference": "Payer Negotiation Mandate (pending approval)",
                    "strategy": "NEGOTIATE",
                    "required_contexts": ["PY-07", "PY-08", "PY-12", "PY-13"],
                    "conditions": [
                        {"field": "py07_status", "any_of": ["PASS"]},
                        {"field": "py12_status", "any_of": ["PASS", "NEEDS_REVIEW"]},
                    ],
                    "financial_conditions": [],
                    "next_action": "Hold until negotiation mandate is approved.",
                    "rationale": "Template placeholder awaiting executive approval.",
                    "precedence": 100,
                    "owner": "Pending Negotiation Lead",
                    "approver": None,
                }
            ],
            "offer_range_rules": [],
            "concession_rules": [],
        },
    ),
    "PY-16": RuleTemplateMetadata(
        agent_id="PY-16",
        agent_name="IDR Readiness",
        configuration_name="Pre-IDR Escalation & Readiness Gate Governance Template",
        configuration_version="2026.1-TEMPLATE",
        effective_date="2026-01-01",
        expiration_date=None,
        source_reference="45 CFR § 149.510; Internal IDR Gate Policy (pending Compliance/Legal approval)",
        approval_status="PENDING_APPROVAL",
        approving_authority="PENDING_COMPLIANCE_AND_LEGAL_APPROVAL",
        scope="TENANT_OR_ENVIRONMENT",
        environment_scope=os.getenv("APP_ENV", "production") or "production",
        env_var="PREIDR_PY16_CONFIG_JSON",
        payload_key="readiness_config",
        required_fields=[
            "ruleset_version",
            "rules[].rule_id",
            "rules[].rule_version",
            "rules[].source_reference",
            "rules[].approval_status",
            "rules[].required_dimensions",
            "rules[].required_approval_ids",
        ],
        validation_rules=[
            "Exactly one active approved ReadinessRule permitted at evaluation time; multiple trigger CONFLICT",
            "Approved production readiness rules require approved_by and approved_at plus valid effective dates",
            "Missing approval or unapproved policy yields UNKNOWN/BLOCKED; never authorizes IDR submission",
        ],
        pending_approval_items=[
            "Approved critical_blocker_dimensions and mandatory human approval gate IDs",
            "Approved required_evidence_types list per dispute pathway",
        ],
        template_payload={
            "ruleset_version": "2026.1-TEMPLATE",
            "configuration_name": "Pre-IDR Escalation & Readiness Gate Governance Template",
            "effective_date": "2026-01-01",
            "expiration_date": None,
            "approval_status": "PENDING_APPROVAL",
            "approving_authority": "PENDING_COMPLIANCE_AND_LEGAL_APPROVAL",
            "allow_test_fixtures": False,
            "rules": [
                {
                    "rule_id": "PY16-READY-TEMPLATE-01",
                    "rule_version": "2026.1-TEMPLATE",
                    "source_reference": "Internal Pre-IDR Gate Charter (pending sign-off)",
                    "enabled": False,
                    "approval_status": "pending_approval",
                    "effective_from": "2026-01-01",
                    "effective_to": None,
                    "fixture_only": False,
                    "required_dimensions": [
                        "qpa",
                        "eligibility",
                        "deadline",
                        "batching",
                        "financial",
                        "triage",
                        "negotiation",
                        "evidence",
                        "approval",
                    ],
                    "critical_blocker_dimensions": ["eligibility", "deadline", "qpa", "evidence"],
                    "required_evidence_types": ["EOB"],
                    "required_approval_ids": ["human-review-lifecycle"],
                }
            ],
        },
    ),
}


def get_rule_templates() -> list[dict[str, Any]]:
    """Return all validated rule configuration templates for PY-05..PY-16."""
    items: list[dict[str, Any]] = []
    for template in _RULE_TEMPLATES.values():
        dumped = template.model_dump(mode="json")
        dumped["required_reviewer_role"] = REQUIRED_REVIEWER_ROLES.get(
            template.agent_id,
            dumped.get("required_reviewer_role") or "COMPLIANCE",
        )
        items.append(dumped)
    return items


def get_rule_template(agent_id: str) -> dict[str, Any]:
    normalized = agent_id.strip().upper()
    if normalized not in _RULE_TEMPLATES:
        raise ValueError(f"Unsupported configurable agent_id '{agent_id}'.")
    dumped = _RULE_TEMPLATES[normalized].model_dump(mode="json")
    dumped["required_reviewer_role"] = REQUIRED_REVIEWER_ROLES.get(
        normalized,
        dumped.get("required_reviewer_role") or "COMPLIANCE",
    )
    return dumped


def _extract_effective_window_from_payload(
    agent_id: str,
    payload: Mapping[str, Any],
) -> tuple[str | None, str | None, str, str, str | None, str | None]:
    """Extract (effective_date, expiration_date, approval_status, ruleset_version, ruleset_id, approving_authority)."""
    top_eff = payload.get("effective_date") or payload.get("effective_from")
    top_exp = payload.get("expiration_date") or payload.get("effective_to")
    top_app = payload.get("approval_status")
    top_auth = payload.get("approving_authority") or payload.get("approver")
    ruleset_ver = str(payload.get("ruleset_version") or payload.get("rule_version") or "UNCONFIGURED")
    ruleset_id = str(payload.get("ruleset_id") or payload.get("rule_id") or "")

    if agent_id in ("PY-07", "PY-08"):
        prov = str(payload.get("provenance") or "CONFIGURED").upper()
        default_app = "APPROVED" if prov == "CONFIGURED" else "UNCONFIGURED"
        approval = normalize_approval_status(top_app, default=default_app)
        return (
            str(top_eff) if top_eff else None,
            str(top_exp) if top_exp else None,
            approval,
            ruleset_ver,
            ruleset_id or None,
            str(top_auth) if top_auth else None,
        )

    if agent_id == "PY-15":
        rules_list = list(payload.get("negotiation_rules") or []) + list(payload.get("offer_range_rules") or []) + list(payload.get("concession_rules") or [])
    else:
        rules_list = list(payload.get("rules") or [])

    if rules_list and isinstance(rules_list[0], Mapping):
        first = rules_list[0]
        eff = top_eff or first.get("effective_from") or first.get("effective_date")
        exp = top_exp or first.get("effective_to") or first.get("expiration_date")
        app = normalize_approval_status(top_app or first.get("approval_status"), default="DRAFT")
        auth = top_auth or first.get("approver") or first.get("approved_by")
        rid = ruleset_id or str(first.get("rule_id") or "")
        return (
            str(eff) if eff else None,
            str(exp) if exp else None,
            app,
            ruleset_ver,
            rid or None,
            str(auth) if auth else None,
        )

    return (
        str(top_eff) if top_eff else None,
        str(top_exp) if top_exp else None,
        normalize_approval_status(top_app, default="DRAFT" if top_app else "UNCONFIGURED"),
        ruleset_ver,
        ruleset_id or None,
        str(top_auth) if top_auth else None,
    )


def strip_governance_metadata(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        return {}
    return {k: v for k, v in payload.items() if k not in _GOVERNANCE_META_KEYS}


def evaluate_policy_runtime_governance(
    agent_id: str,
    resolved_cfg: Mapping[str, Any] | None,
    *,
    as_of: date | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Determine whether resolved PY-05/06/09 policy is approved & active, returning governance telemetry."""
    template = _RULE_TEMPLATES[agent_id]
    env_name = os.getenv("APP_ENV", "production") or "production"
    if not isinstance(resolved_cfg, Mapping):
        return False, AgentConfigurationGovernance(
            agent_id=agent_id,
            configuration_status="UNCONFIGURED",
            configuration_name=template.configuration_name,
            approval_status="UNCONFIGURED",
            rule_origin="PRODUCTION",
            required_reviewer_role=template.required_reviewer_role,
            source_reference=template.source_reference,
            scope="UNCONFIGURED",
            environment=env_name,
        ).model_dump(mode="json")

    eff = resolved_cfg.get("effective_date")
    exp = resolved_cfg.get("expiration_date")
    is_legacy_env = bool(resolved_cfg.get("_legacy_env_configured"))
    approval = normalize_approval_status(
        resolved_cfg.get("approval_status"),
        default="APPROVED" if is_legacy_env else "PENDING_APPROVAL",
    )
    authority = resolved_cfg.get("approving_authority")
    rule_origin_raw = str(resolved_cfg.get("rule_origin") or "PRODUCTION").upper()
    rule_origin: RuleOriginType = "SYNTHETIC_DEMO" if rule_origin_raw == "SYNTHETIC_DEMO" else "PRODUCTION"
    tenant_id = resolved_cfg.get("tenant_id")
    env_scope = str(resolved_cfg.get("environment_scope") or env_name)

    win_ok, win_status, win_msg = evaluate_effective_window(
        effective_from=eff,
        effective_to=exp,
        as_of=as_of,
    )
    errors: list[str] = []
    if not win_ok and win_status:
        status: RuleConfigurationStatus = win_status  # type: ignore[assignment]
        if win_msg:
            errors.append(win_msg)
        usable = False
    elif approval == "APPROVED":
        status = "CONFIGURED"
        usable = True
    elif approval in ("PENDING_APPROVAL", "DRAFT"):
        status = "PENDING_APPROVAL"
        usable = False
    else:
        status = "UNCONFIGURED"
        usable = False

    return usable, AgentConfigurationGovernance(
        agent_id=agent_id,
        configuration_status=status,
        configuration_name=str(resolved_cfg.get("configuration_name") or template.configuration_name),
        rule_id=str(resolved_cfg.get("ruleset_id") or "") or None,
        rule_version=str(resolved_cfg.get("ruleset_version") or "UNCONFIGURED"),
        ruleset_version=str(resolved_cfg.get("ruleset_version") or "UNCONFIGURED"),
        effective_date=str(eff) if eff else None,
        expiration_date=str(exp) if exp else None,
        approval_status=approval,
        approving_authority=str(authority) if authority else None,
        rule_origin=rule_origin,
        required_reviewer_role=str(resolved_cfg.get("required_reviewer_role") or template.required_reviewer_role),
        source_reference=str(resolved_cfg.get("source_reference") or template.source_reference),
        scope="TENANT" if tenant_id else "ENVIRONMENT",
        tenant_id=str(tenant_id) if tenant_id else None,
        environment=env_scope,
        validation_errors=errors,
    ).model_dump(mode="json")


def validate_agent_configuration_payload(
    agent_id: str,
    raw_config: Mapping[str, Any],
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Strictly validate a rule configuration payload against the target agent schema."""
    normalized_agent = agent_id.strip().upper()
    if normalized_agent not in _RULE_TEMPLATES:
        raise ValueError(f"Unsupported configurable agent_id '{agent_id}'.")
    if not isinstance(raw_config, Mapping):
        raise ValueError("Configuration payload must be a JSON object.")

    payload = dict(raw_config)
    raw_origin = str(payload.get("rule_origin") or "PRODUCTION").strip().upper()
    if raw_origin not in ("PRODUCTION", "SYNTHETIC_DEMO"):
        raise ValueError(f"Unsupported rule_origin '{raw_origin}'. Expected PRODUCTION or SYNTHETIC_DEMO.")
    req_role = str(
        payload.get("required_reviewer_role")
        or REQUIRED_REVIEWER_ROLES.get(normalized_agent, "COMPLIANCE")
    ).strip() or "COMPLIANCE"
    strict_payload = {
        k: v for k, v in payload.items() if k not in ("rule_origin", "required_reviewer_role")
    }

    if normalized_agent == "PY-05":
        from backend.app.modules.payer_preidr.services.qpa_validation_service import (
            load_qpa_rules,
        )
        cfg_model = PY05RuleConfigPayload.model_validate(payload)
        load_qpa_rules(json.dumps({
            "tolerance": str(cfg_model.tolerance),
            "approved_methodologies": cfg_model.approved_methodologies,
        }))
        validated = cfg_model.model_dump(mode="json")
        name = str(cfg_model.configuration_name or _RULE_TEMPLATES["PY-05"].configuration_name)
        ruleset_id = str(cfg_model.ruleset_id)
        rule_version = str(cfg_model.ruleset_version)
        source_ref = str(cfg_model.source_reference)
    elif normalized_agent == "PY-06":
        from backend.app.modules.payer_preidr.services.payment_validation_service import (
            load_payment_validation_config,
        )
        cfg_model = PY06RuleConfigPayload.model_validate(payload)
        load_payment_validation_config(json.dumps({
            "comparison_tolerance": str(cfg_model.comparison_tolerance),
            "paid_must_not_exceed_allowed": cfg_model.paid_must_not_exceed_allowed,
            "interpret_reason_codes": cfg_model.interpret_reason_codes,
        }))
        validated = cfg_model.model_dump(mode="json")
        name = str(cfg_model.configuration_name or _RULE_TEMPLATES["PY-06"].configuration_name)
        ruleset_id = str(cfg_model.ruleset_id)
        rule_version = str(cfg_model.ruleset_version)
        source_ref = str(cfg_model.source_reference)
    elif normalized_agent == "PY-09":
        from backend.app.modules.payer_preidr.services.evidence_readiness_service import (
            load_evidence_rules,
        )
        cfg_model = PY09RuleConfigPayload.model_validate(payload)
        load_evidence_rules(json.dumps(cfg_model.evidence_rules))
        validated = cfg_model.model_dump(mode="json")
        name = str(cfg_model.configuration_name or _RULE_TEMPLATES["PY-09"].configuration_name)
        ruleset_id = str(cfg_model.ruleset_id)
        rule_version = str(cfg_model.ruleset_version)
        source_ref = str(cfg_model.source_reference)
    elif normalized_agent == "PY-07":
        from backend.app.modules.payer_preidr.services.eligibility_pathway_service import (
            EligibilityRuleSet,
        )
        normalized = {**strict_payload}
        normalized.setdefault("provenance", "CONFIGURED")
        validated = EligibilityRuleSet.model_validate(normalized).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-07"].configuration_name)
        ruleset_id = str(validated["ruleset_id"])
        rule_version = str(validated["ruleset_version"])
        source_ref = str(validated["source_description"])
    elif normalized_agent == "PY-08":
        from backend.app.modules.payer_preidr.services.deadline_compliance_service import (
            DeadlineRuleSet,
        )
        normalized = {**strict_payload}
        normalized.setdefault("provenance", "CONFIGURED")
        validated = DeadlineRuleSet.model_validate(normalized).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-08"].configuration_name)
        ruleset_id = str(validated["ruleset_id"])
        rule_version = str(validated["ruleset_version"])
        source_ref = str(validated["source_description"])
    elif normalized_agent == "PY-11":
        from backend.app.modules.payer_preidr.agents.py11_batching.schemas import BatchingConfig
        validated = BatchingConfig.model_validate(strict_payload).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-11"].configuration_name)
        first = (validated.get("rules") or [{}])[0]
        ruleset_id = str(first.get("rule_id") or "PY11-RULESET")
        rule_version = str(validated["ruleset_version"])
        source_ref = str(first.get("source_reference") or _RULE_TEMPLATES["PY-11"].source_reference)
    elif normalized_agent == "PY-12":
        from backend.app.modules.payer_preidr.agents.py12_financial_exposure.schemas import PY12Config
        validated = PY12Config.model_validate(strict_payload).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-12"].configuration_name)
        first = (validated.get("rules") or [{}])[0]
        ruleset_id = str(first.get("rule_id") or "PY12-RULESET")
        rule_version = str(validated["ruleset_version"])
        source_ref = str(first.get("source_reference") or _RULE_TEMPLATES["PY-12"].source_reference)
    elif normalized_agent == "PY-13":
        from backend.app.modules.payer_preidr.agents.py13_dispute_triage.schemas import PY13Config
        validated = PY13Config.model_validate(strict_payload).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-13"].configuration_name)
        first = (validated.get("rules") or [{}])[0]
        ruleset_id = str(first.get("rule_id") or "PY13-RULESET")
        rule_version = str(validated["ruleset_version"])
        source_ref = str(first.get("source_reference") or _RULE_TEMPLATES["PY-13"].source_reference)
    elif normalized_agent == "PY-15":
        from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import PY15Config
        validated = PY15Config.model_validate(strict_payload).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-15"].configuration_name)
        all_r = list(validated.get("negotiation_rules") or []) + list(validated.get("offer_range_rules") or []) + list(validated.get("concession_rules") or [])
        first = all_r[0] if all_r else {}
        ruleset_id = str(first.get("rule_id") or "PY15-RULESET")
        rule_version = str(validated["ruleset_version"])
        source_ref = str(first.get("source_reference") or _RULE_TEMPLATES["PY-15"].source_reference)
    else:  # PY-16
        from backend.app.modules.payer_preidr.agents.py16_idr_readiness.schemas import PY16Config
        validated = PY16Config.model_validate(strict_payload).model_dump(mode="json")
        name = str(payload.get("configuration_name") or _RULE_TEMPLATES["PY-16"].configuration_name)
        first = (validated.get("rules") or [{}])[0]
        ruleset_id = str(first.get("rule_id") or "PY16-RULESET")
        rule_version = str(validated["ruleset_version"])
        source_ref = str(first.get("source_reference") or _RULE_TEMPLATES["PY-16"].source_reference)

    eff_str, exp_str, approval_status, _, _, authority = _extract_effective_window_from_payload(
        normalized_agent, validated
    )
    eff_date = parse_iso_date_strict(eff_str) or date(2026, 1, 1)
    exp_date = parse_iso_date_strict(exp_str)
    active_window, window_status, window_reason = evaluate_effective_window(
        effective_from=eff_date,
        effective_to=exp_date,
        as_of=as_of,
    )
    return {
        "valid": True,
        "agent_id": normalized_agent,
        "configuration_name": name,
        "ruleset_id": ruleset_id,
        "rule_version": rule_version,
        "effective_date": eff_date.isoformat(),
        "expiration_date": exp_date.isoformat() if exp_date else None,
        "approval_status": approval_status,
        "approving_authority": authority,
        "rule_origin": raw_origin,
        "required_reviewer_role": req_role,
        "source_reference": source_ref,
        "effective_window_active": active_window,
        "window_status": window_status,
        "window_reason": window_reason,
        "validated_payload": validated,
    }


def resolve_runtime_agent_config(
    agent_id: str,
    *,
    explicit_override: Mapping[str, Any] | None = None,
    checkpoint_snapshot: Mapping[str, Any] | None = None,
    organization_id: str | None = None,
    environment_scope: str | None = None,
) -> dict[str, Any] | None:
    """Resolve effective config with deterministic precedence:
    checkpoint_snapshot -> explicit_override -> tenant DB active -> env var -> None.
    """
    normalized = agent_id.strip().upper()
    if isinstance(checkpoint_snapshot, Mapping) and normalized in checkpoint_snapshot:
        snap = checkpoint_snapshot.get(normalized)
        if isinstance(snap, Mapping):
            return dict(snap)

    if isinstance(explicit_override, Mapping):
        return dict(explicit_override)

    if organization_id:
        try:
            from backend.app.modules.payer_preidr.repositories import (
                rule_configuration_repository,
            )
            env_name = environment_scope or os.getenv("APP_ENV", "production") or "production"
            row = rule_configuration_repository.get_active_tenant_rule_configuration(
                organization_id,
                normalized,
                environment_scope=env_name,
            )
            if row and isinstance(row.get("config_payload"), Mapping):
                merged = dict(row["config_payload"])
                if row.get("configuration_name"):
                    merged["configuration_name"] = row.get("configuration_name")
                if row.get("approval_status"):
                    merged["approval_status"] = (
                        str(row["approval_status"]).lower()
                        if normalized in ("PY-11", "PY-12", "PY-13", "PY-15", "PY-16")
                        else row["approval_status"]
                    )
                if row.get("approving_authority"):
                    merged["approving_authority"] = row.get("approving_authority")
                if row.get("effective_date"):
                    merged["effective_date"] = row.get("effective_date")
                if row.get("expiration_date") is not None:
                    merged["expiration_date"] = row.get("expiration_date")
                merged["tenant_id"] = str(organization_id)
                merged["environment_scope"] = row.get("environment_scope") or env_name
                if normalized in ("PY-05", "PY-06", "PY-09"):
                    merged["rule_origin"] = row.get("rule_origin") or merged.get("rule_origin") or "PRODUCTION"
                    merged["required_reviewer_role"] = (
                        row.get("required_reviewer_role")
                        or merged.get("required_reviewer_role")
                        or REQUIRED_REVIEWER_ROLES.get(normalized, "COMPLIANCE")
                    )
                return merged
        except Exception:
            # Database may be uninitialized in isolated unit tests; fall through to env lookup.
            pass

    template = _RULE_TEMPLATES.get(normalized)
    if template:
        raw = os.getenv(template.env_var)
        if raw and raw.strip():
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError(f"{template.env_var} must be a JSON object.")
            if normalized in ("PY-05", "PY-06", "PY-09") and "approval_status" not in parsed:
                if normalized == "PY-09" and "evidence_rules" not in parsed:
                    return {"evidence_rules": parsed, "_legacy_env_configured": True}
                return {**parsed, "_legacy_env_configured": True}
            return parsed
    return None


def _to_inventory_status(config_status: str) -> Literal["CONFIGURED", "PENDING_APPROVAL", "MISSING", "EXPIRED", "INVALID"]:
    if config_status == "CONFIGURED":
        return "CONFIGURED"
    if config_status == "EXPIRED":
        return "EXPIRED"
    if config_status in ("INVALID", "CONFLICT"):
        return "INVALID"
    if config_status in ("PENDING_APPROVAL", "NOT_YET_EFFECTIVE"):
        return "PENDING_APPROVAL"
    return "MISSING"


def _build_remaining_agent_dependencies(
    *,
    ref_date: date,
    payer_profile: Any,
    agent_inventory_by_id: Mapping[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    from backend.app.core.llm import (
        LLMConfigurationError,
        get_embedding_config,
        get_llm_config,
        validate_embedding_config,
        validate_llm_config,
    )
    from backend.app.modules.payer_preidr.services.communication_quality_service import (
        load_communication_quality_config,
    )
    from backend.app.modules.payer_preidr.services.qpa_validation_service import (
        load_qpa_rules,
    )
    from backend.app.modules.payer_preidr.services.similar_dispute_service import (
        load_similarity_config,
    )

    deps: list[dict[str, Any]] = []

    # PY-01
    deps.append({
        "agent_id": "PY-01",
        "agent_name": "Dispute Intake",
        "rule_name": "Dispute Intake Validation & Duplicate Detection",
        "purpose": "Required field validation, financial parsing, and tenant duplicate detection.",
        "inventory_status": "CONFIGURED",
        "approval_status": "APPROVED",
        "rule_version": "core-v1",
        "effective_date": "2026-01-01",
        "expiration_date": None,
        "source_reference": "backend/app/modules/payer_preidr/services/intake_service.py",
        "missing_information": [],
    })

    # PY-02
    llm_cfg = get_llm_config()
    try:
        validate_llm_config(llm_cfg)
        py02_status: Literal["CONFIGURED", "PENDING_APPROVAL", "MISSING", "EXPIRED", "INVALID"] = (
            "CONFIGURED" if llm_cfg.enabled else "MISSING"
        )
        py02_missing = [] if llm_cfg.enabled else ["Set LLM_ENABLED=true and GROQ_API_KEY for live document AI."]
    except LLMConfigurationError as exc:
        py02_status = "INVALID"
        py02_missing = [str(exc)]
    deps.append({
        "agent_id": "PY-02",
        "agent_name": "Document Intelligence",
        "rule_name": "OCR & AI Document Classification/Extraction Provider",
        "purpose": "OCR/text extraction, classification, and source-grounded field extraction.",
        "inventory_status": py02_status,
        "approval_status": "APPROVED" if py02_status == "CONFIGURED" else "PENDING_APPROVAL",
        "rule_version": f"{llm_cfg.provider}:{llm_cfg.model or 'unset'}",
        "effective_date": ref_date.isoformat(),
        "expiration_date": None,
        "source_reference": "LLM_PROVIDER / GROQ_MODEL / local OCR adapter",
        "missing_information": py02_missing,
    })

    # PY-03
    deps.append({
        "agent_id": "PY-03",
        "agent_name": "Claim Reconciliation",
        "rule_name": "Intake-to-Document Field Reconciliation",
        "purpose": "Compare dispute intake fields against extracted document values and flag conflicts.",
        "inventory_status": "CONFIGURED",
        "approval_status": "APPROVED",
        "rule_version": "core-v1",
        "effective_date": "2026-01-01",
        "expiration_date": None,
        "source_reference": "backend/app/modules/payer_preidr/services/claim_reconciliation_service.py",
        "missing_information": [],
    })

    # PY-04
    deps.append({
        "agent_id": "PY-04",
        "agent_name": "Data Validation",
        "rule_name": "X12 WPC CARC/RARC Code Reference & Claim Type Validation",
        "purpose": "Validate ICD-10/CPT formats, dates, monetary fields, and X12 CARC/RARC codes.",
        "inventory_status": "CONFIGURED",
        "approval_status": "APPROVED",
        "rule_version": payer_profile.code_references.reference_version,
        "effective_date": payer_profile.code_references.effective_date,
        "expiration_date": None,
        "source_reference": payer_profile.code_references.authoritative_source,
        "missing_information": [],
    })

    # PY-05
    py05_item = agent_inventory_by_id.get("PY-05")
    if py05_item and py05_item["normalized_inventory_status"] != "MISSING":
        deps.append({
            "agent_id": "PY-05",
            "agent_name": py05_item["agent_name"],
            "rule_name": py05_item["configuration_name"],
            "purpose": "Verify QPA inputs, tolerances, and approved calculation methodologies.",
            "inventory_status": py05_item["normalized_inventory_status"],
            "approval_status": py05_item["approval_status"],
            "rule_origin": py05_item.get("rule_origin", "PRODUCTION"),
            "required_reviewer_role": py05_item.get("required_reviewer_role", REQUIRED_REVIEWER_ROLES["PY-05"]),
            "rule_version": py05_item["rule_version"],
            "effective_date": py05_item["effective_date"],
            "expiration_date": py05_item["expiration_date"],
            "source_reference": py05_item["source_reference"],
            "missing_information": py05_item["validation_errors"] or py05_item["pending_approval_items"],
        })
    else:
        try:
            qpa_rules = load_qpa_rules()
            qpa_configured = qpa_rules.get("source") == "CONFIGURED"
            py05_status: Literal["CONFIGURED", "PENDING_APPROVAL", "MISSING", "EXPIRED", "INVALID"] = (
                "CONFIGURED" if qpa_configured else "MISSING"
            )
            py05_missing = (
                []
                if qpa_configured
                else ["Approved QPA methodologies (PREIDR_QPA_RULES_JSON) not supplied; only tolerance ($0.01) & input checks run."]
            )
        except ValueError as exc:
            py05_status = "INVALID"
            py05_missing = [str(exc)]
        deps.append({
            "agent_id": "PY-05",
            "agent_name": "QPA Validation",
            "rule_name": "Qualified Payment Amount (QPA) Methodology & Tolerance Rules",
            "purpose": "Verify QPA inputs, tolerances, and approved calculation methodologies.",
            "inventory_status": py05_status,
            "approval_status": "APPROVED" if py05_status == "CONFIGURED" else "UNCONFIGURED",
            "rule_origin": "PRODUCTION",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-05"],
            "rule_version": "qpa-configured" if py05_status == "CONFIGURED" else "NONE",
            "effective_date": None,
            "expiration_date": None,
            "source_reference": "PREIDR_QPA_RULES_JSON (45 CFR § 149.140 payer methodology policy)",
            "missing_information": py05_missing,
        })

    # PY-06 & PY-09 (shared PayerPolicyConfig unless tenant DB / env override exists)
    payer_prov = payer_profile.rule_provenance
    win_ok, win_status, win_msg = evaluate_effective_window(
        effective_from=payer_profile.effective_date if payer_prov == "CONFIGURED" else None,
        effective_to=payer_profile.expiration_date if payer_prov == "CONFIGURED" else None,
        as_of=ref_date,
    )
    if payer_prov == "CONFIGURED":
        policy_inv_status: Literal["CONFIGURED", "PENDING_APPROVAL", "MISSING", "EXPIRED", "INVALID"] = (
            "CONFIGURED" if win_ok else _to_inventory_status(win_status or "EXPIRED")
        )
        policy_app = "APPROVED"
        policy_missing = [win_msg] if win_msg else []
    else:
        policy_inv_status = "PENDING_APPROVAL" if payer_prov == "SYNTHETIC_DEMO" else "MISSING"
        policy_app = "PENDING_APPROVAL"
        policy_missing = [
            "Approved production PREIDR_PAYER_CONFIG_JSON policy profile not set (using SYNTHETIC_DEMO profile)."
        ]

    py06_item = agent_inventory_by_id.get("PY-06")
    if py06_item and py06_item["normalized_inventory_status"] != "MISSING":
        deps.append({
            "agent_id": "PY-06",
            "agent_name": py06_item["agent_name"],
            "rule_name": py06_item["configuration_name"],
            "purpose": "Validate billed/allowed/paid tolerances and CARC/RARC adjustments.",
            "inventory_status": py06_item["normalized_inventory_status"],
            "approval_status": py06_item["approval_status"],
            "rule_origin": py06_item.get("rule_origin", "PRODUCTION"),
            "required_reviewer_role": py06_item.get("required_reviewer_role", REQUIRED_REVIEWER_ROLES["PY-06"]),
            "rule_version": py06_item["rule_version"],
            "effective_date": py06_item["effective_date"],
            "expiration_date": py06_item["expiration_date"],
            "source_reference": py06_item["source_reference"],
            "missing_information": py06_item["validation_errors"] or py06_item["pending_approval_items"],
        })
    else:
        deps.append({
            "agent_id": "PY-06",
            "agent_name": "Payment Validation",
            "rule_name": "Payer Payment Reconciliation & Reason Code Policy",
            "purpose": "Validate billed/allowed/paid tolerances and CARC/RARC adjustments.",
            "inventory_status": policy_inv_status,
            "approval_status": policy_app,
            "rule_origin": "SYNTHETIC_DEMO" if payer_prov == "SYNTHETIC_DEMO" else "PRODUCTION",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-06"],
            "rule_version": payer_profile.policy_version,
            "effective_date": payer_profile.effective_date,
            "expiration_date": payer_profile.expiration_date,
            "source_reference": "PREIDR_PAYER_CONFIG_JSON / PREIDR_PAYMENT_RULES_JSON",
            "missing_information": policy_missing,
        })

    # Insert PY-07, PY-08 from agent_inventory_by_id
    for aid, purpose in (
        ("PY-07", "Classify dispute types and determine Federal IDR / alternative pathway eligibility."),
        ("PY-08", "Calculate statutory open-negotiation / IDR deadlines and compliance status."),
    ):
        item = agent_inventory_by_id[aid]
        deps.append({
            "agent_id": aid,
            "agent_name": item["agent_name"],
            "rule_name": item["configuration_name"],
            "purpose": purpose,
            "inventory_status": item["normalized_inventory_status"],
            "approval_status": item["approval_status"],
            "rule_origin": item.get("rule_origin", "PRODUCTION"),
            "required_reviewer_role": item.get("required_reviewer_role", REQUIRED_REVIEWER_ROLES.get(aid, "COMPLIANCE")),
            "rule_version": item["rule_version"],
            "effective_date": item["effective_date"],
            "expiration_date": item["expiration_date"],
            "source_reference": item["source_reference"],
            "missing_information": item["validation_errors"] or item["pending_approval_items"],
        })

    # PY-09
    py09_item = agent_inventory_by_id.get("PY-09")
    if py09_item and py09_item["normalized_inventory_status"] != "MISSING":
        deps.append({
            "agent_id": "PY-09",
            "agent_name": py09_item["agent_name"],
            "rule_name": py09_item["configuration_name"],
            "purpose": "Check supporting documents and mandatory claim fields before negotiation.",
            "inventory_status": py09_item["normalized_inventory_status"],
            "approval_status": py09_item["approval_status"],
            "rule_origin": py09_item.get("rule_origin", "PRODUCTION"),
            "required_reviewer_role": py09_item.get("required_reviewer_role", REQUIRED_REVIEWER_ROLES["PY-09"]),
            "rule_version": py09_item["rule_version"],
            "effective_date": py09_item["effective_date"],
            "expiration_date": py09_item["expiration_date"],
            "source_reference": py09_item["source_reference"],
            "missing_information": py09_item["validation_errors"] or py09_item["pending_approval_items"],
        })
    else:
        deps.append({
            "agent_id": "PY-09",
            "agent_name": "Evidence Readiness",
            "rule_name": "Claim-Type Evidence Checklist & Mandatory Field Policy",
            "purpose": "Check supporting documents and mandatory claim fields before negotiation.",
            "inventory_status": policy_inv_status,
            "approval_status": policy_app,
            "rule_origin": "SYNTHETIC_DEMO" if payer_prov == "SYNTHETIC_DEMO" else "PRODUCTION",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-09"],
            "rule_version": payer_profile.policy_version,
            "effective_date": payer_profile.effective_date,
            "expiration_date": payer_profile.expiration_date,
            "source_reference": "PREIDR_PAYER_CONFIG_JSON / PREIDR_EVIDENCE_RULES_JSON",
            "missing_information": policy_missing,
        })

    # PY-10
    try:
        comm_cfg = load_communication_quality_config()
        py10_missing: list[str] = []
        if not comm_cfg["required_information"]:
            py10_missing.append("Optional PY10_REQUIRED_INFORMATION_JSON checklist not set (AI + heuristic checks active).")
        if not comm_cfg["tone_review_terms"]:
            py10_missing.append("Optional PY10_TONE_REVIEW_TERMS_JSON watchlist not set (default professionalism checks active).")
        py10_status: Literal["CONFIGURED", "PENDING_APPROVAL", "MISSING", "EXPIRED", "INVALID"] = (
            "CONFIGURED" if py02_status == "CONFIGURED" else py02_status
        )
    except ValueError as exc:
        py10_status = "INVALID"
        py10_missing = [str(exc)]
    deps.append({
        "agent_id": "PY-10",
        "agent_name": "Communication Quality",
        "rule_name": "Communication Tone, Completeness & AI Quality Evaluation",
        "purpose": "Evaluate communication drafts for accuracy, clarity, tone, and completeness.",
        "inventory_status": py10_status,
        "approval_status": "APPROVED" if py10_status == "CONFIGURED" else "PENDING_APPROVAL",
        "rule_version": f"{llm_cfg.provider}:{llm_cfg.model or 'unset'}",
        "effective_date": ref_date.isoformat(),
        "expiration_date": None,
        "source_reference": "PY10_MAX_SENTENCE_WORDS / PY10_REQUIRED_INFORMATION_JSON / LLM_PROVIDER",
        "missing_information": py10_missing,
    })

    # PY-11, PY-12, PY-13
    for aid, purpose in (
        ("PY-11", "Group related dispute lines under approved Federal IDR / payer batching rules."),
        ("PY-12", "Calculate dispute exposure, IDR fee assumptions, and cost benchmarks."),
        ("PY-13", "Score and prioritize disputes for analyst triage and SLA escalation."),
    ):
        item = agent_inventory_by_id[aid]
        deps.append({
            "agent_id": aid,
            "agent_name": item["agent_name"],
            "rule_name": item["configuration_name"],
            "purpose": purpose,
            "inventory_status": item["normalized_inventory_status"],
            "approval_status": item["approval_status"],
            "rule_version": item["rule_version"],
            "effective_date": item["effective_date"],
            "expiration_date": item["expiration_date"],
            "source_reference": item["source_reference"],
            "missing_information": item["validation_errors"] or item["pending_approval_items"],
        })

    # PY-14
    emb_cfg = get_embedding_config()
    try:
        sim_cfg = load_similarity_config()
        validate_embedding_config(emb_cfg)
        py14_status: Literal["CONFIGURED", "PENDING_APPROVAL", "MISSING", "EXPIRED", "INVALID"] = (
            "CONFIGURED" if (emb_cfg.enabled and py02_status == "CONFIGURED") else ("MISSING" if not emb_cfg.enabled else py02_status)
        )
        py14_missing = list(py02_missing)
        py14_version = (
            f"{emb_cfg.provider}:{emb_cfg.model} "
            f"(min_score={sim_cfg['minimum_score']}, weights={len(sim_cfg['feature_weights'])})"
        )
    except (LLMConfigurationError, ValueError) as exc:
        py14_status = "INVALID"
        py14_missing = [str(exc)]
        py14_version = f"{emb_cfg.provider}:{emb_cfg.model or 'unset'}"
    deps.append({
        "agent_id": "PY-14",
        "agent_name": "Similar Dispute & Pattern",
        "rule_name": "Similarity Weights, Local Embeddings & AI Pattern Synthesis",
        "purpose": "Find tenant-scoped historical disputes via PostgreSQL vectors and Groq explanation.",
        "inventory_status": py14_status,
        "approval_status": "APPROVED" if py14_status == "CONFIGURED" else "PENDING_APPROVAL",
        "rule_version": py14_version,
        "effective_date": ref_date.isoformat(),
        "expiration_date": None,
        "source_reference": "PY14_SIMILARITY_CONFIG_JSON / LOCAL_EMBEDDING_MODEL / LLM_PROVIDER",
        "missing_information": py14_missing,
    })

    # PY-15, PY-16
    for aid, purpose in (
        ("PY-15", "Recommend negotiation posture, offer range, and concession authority limits."),
        ("PY-16", "Verify readiness gates and human approvals prior to IDR escalation."),
    ):
        item = agent_inventory_by_id[aid]
        deps.append({
            "agent_id": aid,
            "agent_name": item["agent_name"],
            "rule_name": item["configuration_name"],
            "purpose": purpose,
            "inventory_status": item["normalized_inventory_status"],
            "approval_status": item["approval_status"],
            "rule_version": item["rule_version"],
            "effective_date": item["effective_date"],
            "expiration_date": item["expiration_date"],
            "source_reference": item["source_reference"],
            "missing_information": item["validation_errors"] or item["pending_approval_items"],
        })

    return deps


def get_configuration_inventory(
    *,
    organization_id: str | None = None,
    db_records: list[dict[str, Any]] | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Build complete governance inventory showing configured vs pending vs unconfigured items."""
    from backend.app.modules.payer_preidr.services.payer_config_service import (
        load_payer_policy_config,
    )

    ref_date = as_of or datetime.now(timezone.utc).date()
    env_name = os.getenv("APP_ENV", "production") or "production"
    payer_profile = load_payer_policy_config(default_to_synthetic=True)

    configured_policies: list[dict[str, Any]] = [
        {
            "component": "PY-04 · X12 CARC/RARC Code Reference",
            "rule_id": "X12-WPC-REF",
            "rule_version": payer_profile.code_references.reference_version,
            "effective_date": payer_profile.code_references.effective_date,
            "source_reference": payer_profile.code_references.authoritative_source,
            "approval_status": "APPROVED",
            "configuration_status": "CONFIGURED",
            "scope": "GLOBAL_PROJECT_STANDARD",
        },
        {
            "component": "PY-06 / PY-09 · Payer Policy Profile",
            "rule_id": payer_profile.payer_id,
            "rule_version": payer_profile.policy_version,
            "effective_date": payer_profile.effective_date,
            "expiration_date": payer_profile.expiration_date,
            "source_reference": "PREIDR_PAYER_CONFIG_JSON / Legacy Env / Synthetic Demo Profile",
            "approval_status": "APPROVED" if payer_profile.rule_provenance == "CONFIGURED" else "PENDING_APPROVAL",
            "configuration_status": payer_profile.rule_provenance,
            "scope": "ENVIRONMENT",
        },
    ]

    db_by_agent: dict[str, list[dict[str, Any]]] = {}
    for item in db_records or []:
        db_by_agent.setdefault(str(item.get("agent_id")), []).append(item)

    agent_inventory: list[dict[str, Any]] = []
    for agent_id in CONFIGURABLE_AGENT_IDS:
        template = _RULE_TEMPLATES[agent_id]
        agent_rows = db_by_agent.get(agent_id, [])
        active_db = next((r for r in agent_rows if r.get("is_active")), None)
        env_raw = os.getenv(template.env_var)

        config_status: RuleConfigurationStatus = "UNCONFIGURED"
        approval_status = "UNCONFIGURED"
        rule_id: str | None = None
        rule_version = "NONE"
        eff_date: str | None = None
        exp_date: str | None = None
        authority: str | None = None
        rule_origin: RuleOriginType = template.rule_origin
        req_reviewer_role = REQUIRED_REVIEWER_ROLES.get(agent_id, template.required_reviewer_role)
        approved_by: str | None = None
        approved_at: str | None = None
        is_active = bool(active_db)
        source_ref = template.source_reference
        scope = "UNCONFIGURED"
        validation_errors: list[str] = []

        candidate_payload: dict[str, Any] | None = None
        if active_db is not None:
            candidate_payload = dict(active_db.get("config_payload") or {})
            scope = f"TENANT:{active_db.get('environment_scope', env_name)}"
            rule_id = active_db.get("ruleset_id")
            rule_version = str(active_db.get("rule_version") or "NONE")
            eff_date = active_db.get("effective_date")
            exp_date = active_db.get("expiration_date")
            approval_status = str(active_db.get("approval_status") or "PENDING_APPROVAL")
            authority = active_db.get("approving_authority")
            rule_origin = str(active_db.get("rule_origin") or candidate_payload.get("rule_origin") or template.rule_origin).upper()  # type: ignore[assignment]
            req_reviewer_role = str(active_db.get("required_reviewer_role") or req_reviewer_role)
            approved_by = active_db.get("approved_by")
            approved_at = active_db.get("approved_at")
            source_ref = str(active_db.get("source_reference") or source_ref)
        elif agent_rows:
            latest = agent_rows[0]
            candidate_payload = dict(latest.get("config_payload") or {})
            scope = f"TENANT_STAGED:{latest.get('environment_scope', env_name)}"
            rule_id = latest.get("ruleset_id")
            rule_version = str(latest.get("rule_version") or "NONE")
            eff_date = latest.get("effective_date")
            exp_date = latest.get("expiration_date")
            approval_status = str(latest.get("approval_status") or "PENDING_APPROVAL")
            authority = latest.get("approving_authority")
            rule_origin = str(latest.get("rule_origin") or candidate_payload.get("rule_origin") or template.rule_origin).upper()  # type: ignore[assignment]
            req_reviewer_role = str(latest.get("required_reviewer_role") or req_reviewer_role)
            approved_by = latest.get("approved_by")
            approved_at = latest.get("approved_at")
            source_ref = str(latest.get("source_reference") or source_ref)
        elif env_raw and env_raw.strip():
            scope = "ENVIRONMENT"
            try:
                parsed = json.loads(env_raw)
                if agent_id in ("PY-05", "PY-06", "PY-09") and isinstance(parsed, dict) and "approval_status" not in parsed:
                    normalized_env = (
                        {"evidence_rules": parsed}
                        if agent_id == "PY-09" and "evidence_rules" not in parsed
                        else dict(parsed)
                    )
                    normalized_env.setdefault("approval_status", "APPROVED")
                    normalized_env.setdefault("approving_authority", "ENVIRONMENT_POLICY")
                    parsed = normalized_env
                val = validate_agent_configuration_payload(agent_id, parsed, as_of=ref_date)
                candidate_payload = val["validated_payload"]
                rule_id = val["ruleset_id"]
                rule_version = val["rule_version"]
                eff_date = val["effective_date"]
                exp_date = val["expiration_date"]
                approval_status = val["approval_status"]
                authority = val["approving_authority"]
                rule_origin = str(val.get("rule_origin") or template.rule_origin).upper()  # type: ignore[assignment]
                req_reviewer_role = str(val.get("required_reviewer_role") or req_reviewer_role)
                source_ref = val["source_reference"]
            except Exception as exc:
                config_status = "INVALID"
                approval_status = "INVALID"
                validation_errors.append(str(exc))

        if candidate_payload is not None and config_status != "INVALID":
            win_ok, win_status, win_msg = evaluate_effective_window(
                effective_from=eff_date,
                effective_to=exp_date,
                as_of=ref_date,
            )
            if not win_ok and win_status:
                config_status = win_status  # type: ignore[assignment]
                if win_msg:
                    validation_errors.append(win_msg)
            elif approval_status == "APPROVED":
                config_status = "CONFIGURED"
            elif approval_status in ("PENDING_APPROVAL", "DRAFT"):
                config_status = "PENDING_APPROVAL"
            else:
                config_status = "UNCONFIGURED"
        elif agent_rows:
            config_status = "PENDING_APPROVAL"

        agent_inventory.append(
            {
                "agent_id": agent_id,
                "agent_name": template.agent_name,
                "configuration_name": (active_db or (agent_rows[0] if agent_rows else {})).get("configuration_name") or template.configuration_name,
                "configuration_status": config_status,
                "normalized_inventory_status": _to_inventory_status(config_status),
                "approval_status": approval_status,
                "approving_authority": authority or template.approving_authority,
                "rule_origin": rule_origin if rule_origin in ("PRODUCTION", "SYNTHETIC_DEMO") else "PRODUCTION",
                "required_reviewer_role": req_reviewer_role,
                "is_active": is_active,
                "approved_by": approved_by,
                "approved_at": approved_at,
                "rule_id": rule_id,
                "rule_version": rule_version,
                "effective_date": eff_date,
                "expiration_date": exp_date,
                "source_reference": source_ref,
                "scope": scope,
                "env_var": template.env_var,
                "payload_key": template.payload_key,
                "pending_approval_items": template.pending_approval_items,
                "validation_errors": validation_errors,
                "tenant_versions": [
                    {
                        "id": row["id"],
                        "configuration_name": row.get("configuration_name"),
                        "rule_version": row["rule_version"],
                        "ruleset_id": row["ruleset_id"],
                        "approval_status": row["approval_status"],
                        "approving_authority": row["approving_authority"],
                        "rule_origin": row.get("rule_origin", "PRODUCTION"),
                        "required_reviewer_role": row.get("required_reviewer_role"),
                        "source_reference": row.get("source_reference"),
                        "effective_date": row["effective_date"],
                        "expiration_date": row["expiration_date"],
                        "approved_by": row.get("approved_by"),
                        "approved_at": row.get("approved_at"),
                        "is_active": row["is_active"],
                    }
                    for row in agent_rows
                ],
            }
        )

    inventory_by_id = {item["agent_id"]: item for item in agent_inventory}
    all_agent_dependencies = _build_remaining_agent_dependencies(
        ref_date=ref_date,
        payer_profile=payer_profile,
        agent_inventory_by_id=inventory_by_id,
    )

    return {
        "evaluated_at": ref_date.isoformat(),
        "environment": env_name,
        "organization_id": organization_id,
        "configured_policies": configured_policies,
        "configurable_agents": agent_inventory,
        "all_agent_dependencies": all_agent_dependencies,
        "summary": {
            "total_agents": len(agent_inventory),
            "configured": sum(1 for item in agent_inventory if item["configuration_status"] == "CONFIGURED"),
            "pending_approval": sum(1 for item in agent_inventory if item["configuration_status"] == "PENDING_APPROVAL"),
            "unconfigured": sum(1 for item in agent_inventory if item["configuration_status"] == "UNCONFIGURED"),
            "expired": sum(1 for item in agent_inventory if item["configuration_status"] == "EXPIRED"),
            "invalid": sum(1 for item in agent_inventory if item["configuration_status"] == "INVALID"),
            "demo_active": sum(
                1
                for item in agent_inventory
                if item.get("rule_origin") == "SYNTHETIC_DEMO" and item["configuration_status"] == "CONFIGURED"
            ),
            "production_active": sum(
                1
                for item in agent_inventory
                if item.get("rule_origin") != "SYNTHETIC_DEMO" and item["configuration_status"] == "CONFIGURED"
            ),
            "all_16_agents": {
                "total": len(all_agent_dependencies),
                "CONFIGURED": sum(1 for item in all_agent_dependencies if item["inventory_status"] == "CONFIGURED"),
                "PENDING_APPROVAL": sum(1 for item in all_agent_dependencies if item["inventory_status"] == "PENDING_APPROVAL"),
                "MISSING": sum(1 for item in all_agent_dependencies if item["inventory_status"] == "MISSING"),
                "EXPIRED": sum(1 for item in all_agent_dependencies if item["inventory_status"] == "EXPIRED"),
                "INVALID": sum(1 for item in all_agent_dependencies if item["inventory_status"] == "INVALID"),
            },
        },
    }


def build_agent_configuration_governance(
    *,
    agent_id: str,
    config_obj: Any = None,
    selected_rule: Any = None,
    as_of: date | None = None,
    has_active_rules: bool = False,
    ignored_rule_ids: list[str] | None = None,
    conflict_detected: bool = False,
    rule_origin: str | None = None,
    required_reviewer_role: str | None = None,
) -> dict[str, Any]:
    """Compute standardized AgentConfigurationGovernance telemetry for any of the 10 configurable agents."""
    template = _RULE_TEMPLATES[agent_id]
    env_name = (
        getattr(config_obj, "environment_scope", None)
        or os.getenv("APP_ENV", "production")
        or "production"
    )
    tenant_id = getattr(config_obj, "tenant_id", None) if config_obj else None
    config_name = (
        getattr(config_obj, "configuration_name", None)
        or template.configuration_name
    )
    ruleset_ver = getattr(config_obj, "ruleset_version", None) if config_obj else None
    top_eff = getattr(config_obj, "effective_date", None) if config_obj else None
    top_exp = getattr(config_obj, "expiration_date", None) if config_obj else None
    top_app = getattr(config_obj, "approval_status", None) if config_obj else None
    top_auth = getattr(config_obj, "approving_authority", None) if config_obj else None
    req_role = (
        required_reviewer_role
        or (getattr(config_obj, "required_reviewer_role", None) if config_obj else None)
        or REQUIRED_REVIEWER_ROLES.get(agent_id, template.required_reviewer_role)
    )

    if selected_rule is not None:
        rule_id = str(getattr(selected_rule, "rule_id", None) or getattr(selected_rule, "authority_id", None) or "") or None
        rule_ver = str(getattr(selected_rule, "rule_version", None) or ruleset_ver or "") or None
        eff = getattr(selected_rule, "effective_from", None) or getattr(selected_rule, "effective_date", None) or top_eff
        exp = getattr(selected_rule, "effective_to", None) or getattr(selected_rule, "expiration_date", None) or top_exp
        raw_app = getattr(selected_rule, "approval_status", None) or top_app or "APPROVED"
        authority = getattr(selected_rule, "approver", None) or getattr(selected_rule, "approved_by", None) or top_auth
        source_ref = getattr(selected_rule, "source_reference", None) or getattr(selected_rule, "authoritative_source", None) or template.source_reference
    else:
        rule_id = None
        rule_ver = ruleset_ver
        eff = top_eff
        exp = top_exp
        raw_app = top_app
        authority = top_auth
        source_ref = getattr(config_obj, "source_description", None) or template.source_reference

    inferred_demo = (
        str(authority or "").strip().upper().startswith("SYNTHETIC_DEMO")
        or str(rule_ver or "").strip().upper().endswith("-DEMO")
        or str(ruleset_ver or "").strip().upper().endswith("-DEMO")
        or "SYNTHETIC_DEMO" in str(source_ref or "").upper()
    )
    resolved_origin = (
        rule_origin
        or (getattr(config_obj, "rule_origin", None) if config_obj else None)
        or ("SYNTHETIC_DEMO" if inferred_demo else "PRODUCTION")
    )
    if str(resolved_origin).upper() not in ("PRODUCTION", "SYNTHETIC_DEMO"):
        resolved_origin = "PRODUCTION"
    resolved_role = req_role

    eff_str = eff.isoformat() if isinstance(eff, date) else (str(eff) if eff else None)
    exp_str = exp.isoformat() if isinstance(exp, date) else (str(exp) if exp else None)

    norm_app = normalize_approval_status(raw_app, default="UNCONFIGURED")
    warnings: list[str] = []
    validation_errors: list[str] = []

    if conflict_detected:
        status: RuleConfigurationStatus = "CONFLICT"
        warnings.append("Multiple active approved rules conflicted.")
    elif top_eff is not None or top_exp is not None:
        win_ok, win_status, win_msg = evaluate_effective_window(
            effective_from=top_eff,
            effective_to=top_exp,
            as_of=as_of,
        )
        if not win_ok and win_status:
            status = win_status  # type: ignore[assignment]
            if win_msg:
                validation_errors.append(win_msg)
        elif has_active_rules:
            status = "CONFIGURED"
            if norm_app == "UNCONFIGURED":
                norm_app = "APPROVED"
        elif norm_app in ("PENDING_APPROVAL", "DRAFT"):
            status = "PENDING_APPROVAL"
        else:
            status = "UNCONFIGURED"
    elif has_active_rules:
        status = "CONFIGURED"
        if norm_app == "UNCONFIGURED":
            norm_app = "APPROVED"
    elif norm_app in ("PENDING_APPROVAL", "DRAFT"):
        status = "PENDING_APPROVAL"
    else:
        # Check whether config contains unapproved/expired rules even when empty active selection occurred
        candidate_rules: list[Any] = []
        if config_obj is not None:
            for attr in ("rules", "negotiation_rules", "offer_range_rules", "concession_rules"):
                val = getattr(config_obj, attr, None)
                if isinstance(val, list):
                    candidate_rules.extend(val)
        status = "UNCONFIGURED"
        if candidate_rules:
            first_cand = candidate_rules[0]
            cand_app = normalize_approval_status(getattr(first_cand, "approval_status", None), default="DRAFT")
            cand_eff = getattr(first_cand, "effective_from", None) or getattr(first_cand, "effective_date", None)
            cand_exp = getattr(first_cand, "effective_to", None) or getattr(first_cand, "expiration_date", None)
            win_ok, win_status, win_msg = evaluate_effective_window(
                effective_from=cand_eff,
                effective_to=cand_exp,
                as_of=as_of,
            )
            if not win_ok and win_status in ("EXPIRED", "NOT_YET_EFFECTIVE", "INVALID"):
                status = win_status  # type: ignore[assignment]
                if win_msg:
                    validation_errors.append(win_msg)
                norm_app = cand_app
                eff_str = cand_eff.isoformat() if isinstance(cand_eff, date) else (str(cand_eff) if cand_eff else eff_str)
                exp_str = cand_exp.isoformat() if isinstance(cand_exp, date) else (str(cand_exp) if cand_exp else exp_str)
            elif cand_app in ("PENDING_APPROVAL", "DRAFT"):
                status = "PENDING_APPROVAL"
                norm_app = cand_app
            if rule_id is None:
                rule_id = getattr(first_cand, "rule_id", None)
            if not authority:
                authority = getattr(first_cand, "approver", None) or getattr(first_cand, "approved_by", None)

    if ignored_rule_ids:
        warnings.append(f"Ignored inactive/unapproved/out-of-date rules: {', '.join(ignored_rule_ids)}")

    return AgentConfigurationGovernance(
        agent_id=agent_id,
        configuration_status=status,
        configuration_name=config_name,
        rule_id=rule_id,
        rule_version=rule_ver,
        ruleset_version=ruleset_ver,
        effective_date=eff_str,
        expiration_date=exp_str,
        approval_status=norm_app,
        approving_authority=authority,
        rule_origin=str(resolved_origin).upper(),  # type: ignore[arg-type]
        required_reviewer_role=str(resolved_role),
        source_reference=source_ref,
        scope="TENANT" if tenant_id else ("ENVIRONMENT" if config_obj is not None else "UNCONFIGURED"),
        tenant_id=tenant_id,
        environment=env_name,
        validation_errors=validation_errors,
        warnings=warnings,
    ).model_dump(mode="json")


def extract_crm_case_governance(outputs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Summarize configuration status, rule versions, effective dates, and approvals from case outputs."""
    if not isinstance(outputs, Mapping):
        return []
    key_map = (
        ("PY-05", "py05_qpa_validation"),
        ("PY-06", "py06_payment_validation"),
        ("PY-07", "py07_eligibility_pathway"),
        ("PY-08", "py08_deadline_compliance"),
        ("PY-09", "py09_evidence_readiness"),
        ("PY-11", "py11_batching"),
        ("PY-12", "py12_financial_exposure"),
        ("PY-13", "py13_dispute_triage"),
        ("PY-15", "py15_negotiation_strategy"),
        ("PY-16", "py16_idr_readiness"),
    )
    items: list[dict[str, Any]] = []
    for agent_id, output_key in key_map:
        out = outputs.get(output_key)
        if isinstance(out, Mapping) and isinstance(out.get("configuration_governance"), Mapping):
            items.append(dict(out["configuration_governance"]))
            continue
        if isinstance(out, Mapping):
            meta = out.get("metadata") if isinstance(out.get("metadata"), Mapping) else {}
            prov = str(meta.get("rule_provenance") or out.get("rule_source") or "").upper()
            inferred_status: RuleConfigurationStatus = (
                "CONFIGURED" if prov in ("CONFIGURED", "SYNTHETIC_DEMO") else "UNCONFIGURED"
            )
            items.append(
                AgentConfigurationGovernance(
                    agent_id=agent_id,
                    configuration_status=inferred_status,
                    configuration_name=_RULE_TEMPLATES[agent_id].configuration_name,
                    rule_id=str(meta.get("ruleset_id") or out.get("selected_rule_id") or out.get("rule_id") or "") or None,
                    rule_version=str(meta.get("ruleset_version") or meta.get("policy_version") or out.get("selected_rule_version") or out.get("rule_version") or out.get("ruleset_version") or "NONE"),
                    effective_date=meta.get("effective_date"),
                    approval_status=str(out.get("rule_approval_status") or ("APPROVED" if inferred_status == "CONFIGURED" else "UNCONFIGURED")).upper(),
                    rule_origin="SYNTHETIC_DEMO" if prov == "SYNTHETIC_DEMO" else "PRODUCTION",
                    required_reviewer_role=REQUIRED_REVIEWER_ROLES.get(agent_id, "COMPLIANCE"),
                    source_reference=_RULE_TEMPLATES[agent_id].source_reference,
                ).model_dump(mode="json")
            )
        else:
            items.append(
                AgentConfigurationGovernance(
                    agent_id=agent_id,
                    configuration_status="UNCONFIGURED",
                    configuration_name=_RULE_TEMPLATES[agent_id].configuration_name,
                    approval_status="UNCONFIGURED",
                    required_reviewer_role=REQUIRED_REVIEWER_ROLES.get(agent_id, "COMPLIANCE"),
                    source_reference=_RULE_TEMPLATES[agent_id].source_reference,
                ).model_dump(mode="json")
            )
    return items


def get_synthetic_demo_onboarding_bundle() -> dict[str, Any]:
    """Return a validated, clearly labeled SYNTHETIC_DEMO onboarding bundle covering PY-05..PY-16.

    Safety: All entries are explicitly tagged rule_origin='SYNTHETIC_DEMO' and must NEVER be
    confused with legally reviewed production policies.
    """
    demo_authority = "SYNTHETIC_DEMO_SIMULATION_BOARD"
    demo_eff = "2026-01-01"
    demo_exp = "2027-12-31"
    demo_approved_at = "2026-01-01T00:00:00Z"

    entries: list[dict[str, Any]] = [
        {
            "agent_id": "PY-05",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-05"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_id": "PY05-DEMO-2026",
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo QPA Methodology & Tolerance Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "APPROVED",
                "approving_authority": demo_authority,
                "rule_origin": "SYNTHETIC_DEMO",
                "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-05"],
                "source_reference": "SYNTHETIC_DEMO: Modeled benchmark tolerance & indexed rate verification (45 CFR § 149.140 pattern, non-production)",
                "tolerance": "0.01",
                "approved_methodologies": {
                    "CONTRACTED_MEDIAN_2019_INDEXED": {
                        "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                        "version": "2026.1-DEMO",
                    },
                    "ELIGIBLE_DATABASE_RATE": {
                        "methodology_type": "ELIGIBLE_DATABASE_RATE",
                        "version": "2026.1-DEMO",
                    },
                    "FEE_SCHEDULE_PERCENTAGE": {
                        "methodology_type": "FEE_SCHEDULE_PERCENTAGE",
                        "version": "2026.1-DEMO",
                    },
                },
            },
        },
        {
            "agent_id": "PY-06",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-06"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_id": "PY06-DEMO-2026",
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Claim Payment Reconciliation Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "APPROVED",
                "approving_authority": demo_authority,
                "rule_origin": "SYNTHETIC_DEMO",
                "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-06"],
                "source_reference": "SYNTHETIC_DEMO: Modeled payment reconciliation tolerance & X12 CARC/RARC interpretation policy (non-production)",
                "comparison_tolerance": "0.01",
                "paid_must_not_exceed_allowed": True,
                "interpret_reason_codes": True,
            },
        },
        {
            "agent_id": "PY-07",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-07"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_id": "PY07-DEMO-2026",
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Federal IDR & Alternative Pathway Eligibility Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "provenance": "CONFIGURED",
                "approval_status": "APPROVED",
                "approving_authority": demo_authority,
                "source_description": "SYNTHETIC_DEMO: Modeled NSA Federal IDR & NY State IDR eligibility pathways (non-production)",
                "federal_idr": {
                    "rule_id": "FED-IDR-DEMO-01",
                    "rule_version": "2026.1-DEMO",
                    "effective_date": demo_eff,
                    "authoritative_source": "SYNTHETIC_DEMO: Modeled 42 U.S.C. § 300gg-111 / 45 CFR § 149.510 benchmark criteria",
                    "eligible_dispute_types": [
                        "OUT_OF_NETWORK_PAYMENT",
                        "PAYMENT_DISAGREEMENT",
                        "OON_REIMBURSEMENT",
                        "QPA_DISPUTE",
                        "UNDERPAYMENT",
                    ],
                    "eligible_plan_types": ["ERISA_SELF_FUNDED", "FEHB"],
                    "excluded_plan_types": ["MEDICARE", "MEDICAID", "TRICARE"],
                    "excluded_service_categories": ["DENTAL_ROUTINE"],
                    "min_service_date": "2022-01-01",
                    "require_non_zero_dispute_amount": True,
                },
                "alternative_pathways": [
                    {
                        "pathway_id": "ALT-NY-STATE-IDR-DEMO",
                        "pathway_name": "NY State Independent Dispute Resolution (Synthetic Demo)",
                        "jurisdictions": ["NY"],
                        "plan_types": ["COMMERCIAL_FULLY_INSURED"],
                        "dispute_types": ["OUT_OF_NETWORK_PAYMENT", "PAYMENT_DISAGREEMENT", "OON_REIMBURSEMENT"],
                        "min_service_date": "2022-01-01",
                        "rule_reference": "SYNTHETIC_DEMO: NY Financial Services Law Art. 6 model",
                        "priority": 10,
                    }
                ],
            },
        },
        {
            "agent_id": "PY-08",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-08"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_id": "PY08-DEMO-2026",
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Statutory Open-Negotiation & IDR Deadlines Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "provenance": "CONFIGURED",
                "approval_status": "APPROVED",
                "approving_authority": demo_authority,
                "source_description": "SYNTHETIC_DEMO: Modeled 30-business-day open negotiation & 4-business-day IDR window (non-production)",
                "timezone": "America/New_York",
                "holidays": ["2026-01-01", "2026-07-04", "2026-12-25"],
                "weekend_days": [5, 6],
                "default_due_soon_days": 5,
                "rules": [
                    {
                        "rule_id": "DL-DEMO-OPEN-NEG",
                        "deadline_name": "Synthetic Demo 30-Business-Day Open Negotiation Window",
                        "stage": "OPEN_NEGOTIATION",
                        "pathways": ["FEDERAL_IDR"],
                        "trigger_event": "DISPUTE_RECEIVED",
                        "trigger_field": "received_date",
                        "calculation_method": "BUSINESS_DAYS",
                        "offset_days": 30,
                        "due_soon_threshold_days": 5,
                        "completion_event": "NEGOTIATION_CLOSED",
                        "effective_date": demo_eff,
                        "rule_version": "2026.1-DEMO",
                        "authoritative_source": "SYNTHETIC_DEMO: 45 CFR § 149.510(b)(1) model",
                    },
                    {
                        "rule_id": "DL-DEMO-IDR-INIT",
                        "deadline_name": "Synthetic Demo 4-Business-Day Federal IDR Initiation Window",
                        "stage": "FEDERAL_IDR",
                        "pathways": ["FEDERAL_IDR"],
                        "trigger_event": "OPEN_NEGOTIATION_EXPIRED",
                        "trigger_field": "open_negotiation_expired_at",
                        "calculation_method": "BUSINESS_DAYS",
                        "offset_days": 4,
                        "due_soon_threshold_days": 2,
                        "completion_event": "IDR_INITIATED",
                        "effective_date": demo_eff,
                        "rule_version": "2026.1-DEMO",
                        "authoritative_source": "SYNTHETIC_DEMO: 45 CFR § 149.510(b)(2) model",
                    },
                ],
            },
        },
        {
            "agent_id": "PY-09",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-09"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_id": "PY09-DEMO-2026",
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Pre-IDR Evidence Readiness Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "APPROVED",
                "approving_authority": demo_authority,
                "rule_origin": "SYNTHETIC_DEMO",
                "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-09"],
                "source_reference": "SYNTHETIC_DEMO: Claim-type document checklist model (non-production)",
                "evidence_rules": {
                    "professional": ["EOB"],
                    "institutional": ["EOB", "CLAIM_FORM"],
                    "*": ["EOB"],
                },
            },
        },
        {
            "agent_id": "PY-11",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-11"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Federal IDR Claim Batching Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "approved",
                "approving_authority": demo_authority,
                "allow_test_fixtures": False,
                "rules": [
                    {
                        "rule_id": "PY11-DEMO-BATCH-01",
                        "name": "Same-Provider Same-Service-Code Batching (Synthetic Demo)",
                        "description": "Demonstrates batch eligibility for identical provider and CPT/HCPCS code.",
                        "rule_version": "2026.1-DEMO",
                        "approval_status": "approved",
                        "enabled": True,
                        "fixture_only": False,
                        "source_reference": "SYNTHETIC_DEMO: 45 CFR § 149.510(c)(3) pattern",
                        "source_pinpoint": "SYNTHETIC_DEMO § 149.510(c)(3)(i)",
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "grouping_criteria": [
                            {"field": "provider_id", "mode": "must_match"},
                            {"field": "service_code", "mode": "must_match"},
                        ],
                        "min_line_count": 1,
                        "max_line_count": 50,
                        "owner": "Demo Operations Lead",
                        "approver": demo_authority,
                    }
                ],
            },
        },
        {
            "agent_id": "PY-12",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-12"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Financial Exposure & IDR Fee Schedule",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "approved",
                "approving_authority": demo_authority,
                "allow_test_fixtures": False,
                "decimal_places": 2,
                "rules": [
                    {
                        "rule_id": "PY12-DEMO-ADMIN-FEE",
                        "rule_version": "2026.1-DEMO",
                        "name": "Synthetic Demo IDR Administrative Fee",
                        "amount": "115.00",
                        "annual_rate": None,
                        "currency": "USD",
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "approval_status": "approved",
                        "enabled": True,
                        "source_reference": "SYNTHETIC_DEMO: Administrative fee benchmark assumption",
                        "fixture_only": False,
                    },
                    {
                        "rule_id": "PY12-DEMO-IDRE-FEE",
                        "rule_version": "2026.1-DEMO",
                        "name": "Synthetic Demo Single-Dispute IDRE Fee",
                        "amount": "670.00",
                        "annual_rate": None,
                        "currency": "USD",
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "approval_status": "approved",
                        "enabled": True,
                        "source_reference": "SYNTHETIC_DEMO: IDRE entity fee assumption",
                        "fixture_only": False,
                    },
                ],
            },
        },
        {
            "agent_id": "PY-13",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-13"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Pre-IDR Triage & SLA Scoring Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "approved",
                "approving_authority": demo_authority,
                "allow_test_fixtures": False,
                "rules": [
                    {
                        "rule_id": "PY13-DEMO-TRIAGE-01",
                        "rule_version": "2026.1-DEMO",
                        "name": "Synthetic Demo Pre-IDR Triage Policy",
                        "approval_status": "approved",
                        "enabled": True,
                        "fixture_only": False,
                        "source_reference": "SYNTHETIC_DEMO: Payer triage scoring charter",
                        "source_pinpoint": "SYNTHETIC_DEMO Section 4.1",
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "owner": "Demo Operations Lead",
                        "approver": demo_authority,
                        "weights": {
                            "deadline_urgency": "0.5",
                            "financial_exposure": "0.5",
                        },
                        "category_scores": {
                            "deadline_urgency": {
                                "overdue": 100,
                                "due": 80,
                                "on_track": 30,
                                "unknown": 50,
                            },
                            "financial_exposure": {
                                "high": 95,
                                "medium": 65,
                                "low": 25,
                                "unknown": 40,
                            },
                        },
                        "financial_currency": "USD",
                        "financial_amount_basis": "remaining_disputed_amount",
                        "financial_medium_threshold": "1000.00",
                        "financial_high_threshold": "5000.00",
                        "priority_thresholds": {
                            "CRITICAL": 85,
                            "HIGH": 65,
                            "MEDIUM": 40,
                            "LOW": 0,
                        },
                        "escalation_categories": {
                            "deadline_urgency": ["overdue"]
                        },
                        "critical_evidence_gap_escalation": True,
                    }
                ],
            },
        },
        {
            "agent_id": "PY-15",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-15"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo Negotiation Posture & Financial Authority Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "approved",
                "approving_authority": demo_authority,
                "allow_test_fixtures": False,
                "negotiation_rules": [
                    {
                        "rule_id": "PY15-DEMO-NEG-01",
                        "name": "Eligible Federal IDR Open-Negotiation Posture (Synthetic Demo)",
                        "rule_version": "2026.1-DEMO",
                        "enabled": True,
                        "approval_status": "approved",
                        "fixture_only": False,
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "source_reference": "SYNTHETIC_DEMO: Pre-IDR negotiation posture matrix",
                        "strategy": "NEGOTIATE",
                        "required_contexts": ["PY-07", "PY-08", "PY-12", "PY-13"],
                        "conditions": [
                            {"field": "py07_status", "any_of": ["PASS"]},
                            {"field": "py12_status", "any_of": ["PASS", "NEEDS_REVIEW", "UNKNOWN"]},
                        ],
                        "financial_conditions": [],
                        "next_action": "Initiate open negotiation offer within approved FinancialAuthority cap.",
                        "rationale": "Eligible IDR dispute with bounded financial exposure.",
                        "precedence": 100,
                        "owner": "Demo Negotiation Lead",
                        "approver": demo_authority,
                    }
                ],
                "offer_range_rules": [
                    {
                        "rule_id": "PY15-DEMO-OFFER-01",
                        "name": "Standard Negotiation Offer Authority Band (Synthetic Demo)",
                        "rule_version": "2026.1-DEMO",
                        "enabled": True,
                        "approval_status": "approved",
                        "fixture_only": False,
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "source_reference": "SYNTHETIC_DEMO: Finance VP offer cap charter",
                        "owner": "Demo Finance Lead",
                        "approver": demo_authority,
                        "minimum_offer": "100.00",
                        "maximum_offer": "5000.00",
                        "recommended_initial_offer": "750.00",
                        "currency": "USD",
                        "exposure_basis": "remaining_disputed_amount",
                        "required_eligibility_statuses": ["PASS"],
                        "required_deadline_statuses": ["ON_TRACK", "DUE_SOON", "DUE", "UNKNOWN"],
                        "rounding_places": 2,
                        "financial_authority": {
                            "authority_id": "AUTH-DEMO-OFFER-01",
                            "authority_reference": "SYNTHETIC_DEMO-FA-2026-01",
                            "approval_status": "approved",
                            "approved_by": demo_authority,
                            "approved_at": demo_approved_at,
                            "effective_from": demo_eff,
                            "effective_to": demo_exp,
                            "maximum_offer_amount": "5000.00",
                            "maximum_concession_amount": "1500.00",
                            "currency": "USD",
                        },
                    }
                ],
                "concession_rules": [
                    {
                        "rule_id": "PY15-DEMO-CONC-01",
                        "name": "Bounded Concession Band (Synthetic Demo)",
                        "rule_version": "2026.1-DEMO",
                        "enabled": True,
                        "approval_status": "approved",
                        "fixture_only": False,
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "source_reference": "SYNTHETIC_DEMO: Pre-IDR concession ceiling charter",
                        "owner": "Demo Finance Lead",
                        "approver": demo_authority,
                        "maximum_concession_amount": "1500.00",
                        "recommended_concession_amount": "500.00",
                        "currency": "USD",
                        "exposure_basis": "remaining_disputed_amount",
                        "financial_authority": {
                            "authority_id": "AUTH-DEMO-CONC-01",
                            "authority_reference": "SYNTHETIC_DEMO-FA-2026-02",
                            "approval_status": "approved",
                            "approved_by": demo_authority,
                            "approved_at": demo_approved_at,
                            "effective_from": demo_eff,
                            "effective_to": demo_exp,
                            "maximum_offer_amount": "5000.00",
                            "maximum_concession_amount": "1500.00",
                            "currency": "USD",
                        },
                    }
                ],
            },
        },
        {
            "agent_id": "PY-16",
            "required_reviewer_role": REQUIRED_REVIEWER_ROLES["PY-16"],
            "rule_origin": "SYNTHETIC_DEMO",
            "payload": {
                "ruleset_version": "2026.1-DEMO",
                "configuration_name": "Synthetic Demo IDR Readiness Gate Policy",
                "effective_date": demo_eff,
                "expiration_date": demo_exp,
                "approval_status": "approved",
                "approving_authority": demo_authority,
                "allow_test_fixtures": False,
                "rules": [
                    {
                        "rule_id": "PY16-DEMO-READY-01",
                        "rule_version": "2026.1-DEMO",
                        "source_reference": "SYNTHETIC_DEMO: Pre-IDR readiness & approval gate charter",
                        "enabled": True,
                        "approval_status": "approved",
                        "approved_by": demo_authority,
                        "approved_at": demo_approved_at,
                        "effective_from": demo_eff,
                        "effective_to": demo_exp,
                        "fixture_only": False,
                        "required_dimensions": [
                            "qpa",
                            "eligibility",
                            "deadline",
                            "batching",
                            "financial",
                            "triage",
                            "negotiation",
                            "evidence",
                            "approval",
                        ],
                        "critical_blocker_dimensions": ["eligibility", "deadline", "qpa", "evidence"],
                        "required_evidence_types": ["EOB"],
                        "required_approval_ids": ["human-review-lifecycle"],
                    }
                ],
            },
        },
    ]
    # Synthetic examples remain explicitly opt-in fixtures, never production
    # approval. Supply the same provenance fields required by the canonical
    # schemas so onboarding demonstrates the real contract rather than bypassing it.
    for entry in entries:
        if entry["agent_id"] not in {"PY-11", "PY-12", "PY-13", "PY-15", "PY-16"}:
            continue
        payload = entry["payload"]
        payload["allow_test_fixtures"] = True
        if entry["agent_id"] == "PY-15":
            payload["governing_timezone"] = "UTC"
        for key in ("rules", "negotiation_rules", "offer_range_rules", "concession_rules"):
            for rule in payload.get(key, []):
                rule["fixture_only"] = True
                if entry["agent_id"] in {"PY-12", "PY-15"}:
                    rule.setdefault("owner", "Synthetic Demo Policy Owner")
                    rule.setdefault("approver", demo_authority)
                    rule.setdefault("approved_at", demo_approved_at)
                    rule.setdefault("approval_reference", "SYNTHETIC_DEMO:" + rule["rule_id"])
                    rule.setdefault("source_pinpoint", "SYNTHETIC_DEMO: illustrative policy only")
                authority = rule.get("financial_authority")
                if authority:
                    authority["fixture_only"] = True
                    authority.setdefault("owner", "Synthetic Demo Finance Owner")
                    authority.setdefault("source_reference", rule["source_reference"])
    return {
        "bundle_id": "PREIDR-SYNTHETIC-DEMO-V1",
        "rule_origin": "SYNTHETIC_DEMO",
        "notice": (
            "SYNTHETIC DEMO SIMULATION RULES ONLY — Explicitly labeled non-production rulesets for "
            "demonstrating configured end-to-end Pre-IDR workflow behavior. Requires separate "
            "Compliance, Actuarial, Finance, and Legal approval for production use."
        ),
        "approving_authority": demo_authority,
        "entries": entries,
    }
