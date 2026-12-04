"""Deterministic PY-07 Eligibility & Pathway service.

Classifies healthcare payment disputes and evaluates Federal IDR eligibility
and configured alternative resolution pathways using explicit, versioned rules
without fabricating regulatory assumptions or state-specific pathways.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.modules.payer_preidr.schemas.agent_results import (
    EligibilityPathwayInput,
    EligibilityPathwayResult,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    FinancialAmountError,
    decimal_safe_json_value,
    parse_financial_amount,
)
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    AgentConfigurationGovernance,
    evaluate_effective_window,
    normalize_approval_status,
)


class _StrictRuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AlternativePathwayRule(_StrictRuleModel):
    pathway_id: str = Field(min_length=1)
    pathway_name: str = Field(min_length=1)
    jurisdictions: list[str] = Field(default_factory=list)
    plan_types: list[str] = Field(default_factory=list)
    dispute_types: list[str] = Field(default_factory=list)
    min_service_date: str | None = None
    rule_reference: str = Field(min_length=1)
    priority: int = 100


class FederalIdrRuleConfig(_StrictRuleModel):
    rule_id: str = "FED-IDR-CONFIGURED"
    rule_version: str = Field(min_length=1)
    effective_date: str = Field(min_length=1)
    authoritative_source: str = Field(min_length=1)
    eligible_dispute_types: list[str] = Field(min_length=1)
    eligible_plan_types: list[str] = Field(min_length=1)
    excluded_plan_types: list[str] = Field(default_factory=list)
    excluded_service_categories: list[str] = Field(default_factory=list)
    min_service_date: str | None = None
    require_non_zero_dispute_amount: bool = True


class EligibilityRuleSet(_StrictRuleModel):
    ruleset_id: str = Field(min_length=1)
    ruleset_version: str = Field(min_length=1)
    effective_date: str = Field(min_length=1)
    expiration_date: str | None = None
    provenance: Literal["CONFIGURED", "NOT_CONFIGURED"]
    approval_status: str | None = None
    approving_authority: str | None = None
    configuration_name: str | None = None
    tenant_id: str | None = None
    environment_scope: str | None = None
    source_description: str = Field(min_length=1)
    federal_idr: FederalIdrRuleConfig | None = None
    alternative_pathways: list[AlternativePathwayRule] = Field(default_factory=list)


NOT_CONFIGURED_ELIGIBILITY_RULES = EligibilityRuleSet(
    ruleset_id="NONE",
    ruleset_version="NONE",
    effective_date="1970-01-01",
    provenance="NOT_CONFIGURED",
    source_description="No authoritative eligibility ruleset is configured.",
    federal_idr=None,
    alternative_pathways=[],
)


def load_eligibility_rules(raw_rules: str | Mapping[str, Any] | None = None) -> EligibilityRuleSet:
    """Load versioned eligibility rules from argument or PREIDR_ELIGIBILITY_RULES_JSON."""
    if raw_rules is None:
        env_raw = os.getenv("PREIDR_ELIGIBILITY_RULES_JSON")
        if env_raw is None or not env_raw.strip():
            return NOT_CONFIGURED_ELIGIBILITY_RULES
        try:
            parsed = json.loads(env_raw)
        except json.JSONDecodeError as exc:
            raise ValueError("PREIDR_ELIGIBILITY_RULES_JSON must be valid JSON.") from exc
    elif isinstance(raw_rules, str):
        if not raw_rules.strip():
            return NOT_CONFIGURED_ELIGIBILITY_RULES
        try:
            parsed = json.loads(raw_rules)
        except json.JSONDecodeError as exc:
            raise ValueError("Eligibility rules must be valid JSON.") from exc
    elif isinstance(raw_rules, Mapping):
        parsed = dict(raw_rules)
    else:
        raise ValueError("Eligibility rules must be a JSON object or mapping.")

    if not isinstance(parsed, Mapping):
        raise ValueError("Eligibility rules must be a JSON object.")

    normalized = dict(parsed)
    normalized.setdefault("provenance", "CONFIGURED")
    return EligibilityRuleSet.model_validate(normalized)


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, tuple, set, Mapping)) and not value:
            continue
        return value
    return None


def _norm_upper(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip().upper().replace(" ", "_").replace("-", "_")
    return None


def _parse_iso_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = date.fromisoformat(raw)
        return parsed if parsed.isoformat() == raw else None
    except ValueError:
        return None


def _parse_amount(value: Any) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        return None
    try:
        return parse_financial_amount(value, allow_negative=False)
    except FinancialAmountError:
        return None


def _classify_dispute(
    *,
    dispute: Mapping[str, Any],
    claim_nested: Mapping[str, Any],
    eligibility_input: Mapping[str, Any],
    qpa_result: Mapping[str, Any],
    payment_result: Mapping[str, Any],
) -> tuple[str, bool | None, list[str]]:
    """Classify dispute type strictly from observed data without guessing missing fields."""
    explicit_type = _norm_upper(
        _first_present(
            eligibility_input.get("dispute_type"),
            dispute.get("disputeType"),
            claim_nested.get("disputeType"),
        )
    )
    if explicit_type:
        is_payment = explicit_type in {
            "OUT_OF_NETWORK_PAYMENT",
            "PAYMENT_DISAGREEMENT",
            "EMERGENCY_OON",
            "AIR_AMBULANCE_OON",
            "QPA_DISPUTE",
            "UNDERPAYMENT",
            "SURPRISE_BILLING",
        }
        if explicit_type in {"COVERAGE_OR_BENEFIT_DENIAL", "BENEFIT_DENIAL", "MEDICAL_NECESSITY_DENIAL", "AUTHORIZATION_DENIAL"}:
            is_payment = False
        return explicit_type, is_payment, []

    # Check explicit adjudication coverage flag if present
    adjudication = claim_nested.get("adjudication")
    if isinstance(adjudication, Mapping):
        line_decisions = adjudication.get("line_decisions")
        if isinstance(line_decisions, Sequence) and line_decisions and all(
            isinstance(d, Mapping) and d.get("covered") is False for d in line_decisions
        ):
            return "COVERAGE_OR_BENEFIT_DENIAL", False, []

    network_status = _norm_upper(
        _first_present(
            eligibility_input.get("network_status"),
            claim_nested.get("networkStatus"),
            dispute.get("networkStatus"),
        )
    )
    dispute_amount = _parse_amount(dispute.get("amount"))
    if network_status == "OUT_OF_NETWORK" and dispute_amount is not None and dispute_amount > 0:
        return "OUT_OF_NETWORK_PAYMENT", True, []
    if network_status == "IN_NETWORK":
        return "IN_NETWORK_CONTRACTED", True if (dispute_amount and dispute_amount > 0) else None, []

    if qpa_result.get("discrepancies"):
        return "QPA_DISPUTE", True, []

    # If payment amounts exist alongside a positive disputed amount, classify as general payment disagreement
    # but note network_status is unverified if absent.
    allowed_amt = _parse_amount(dispute.get("allowedAmount"))
    paid_amt = _parse_amount(dispute.get("paidAmount"))
    if dispute_amount is not None and dispute_amount > 0 and (allowed_amt is not None or paid_amt is not None or payment_result):
        return "PAYMENT_DISAGREEMENT", True, ["Provider network participation status (in-network vs. out-of-network)"]

    return "UNKNOWN", None, ["Dispute type / classification and network participation status"]


def _evaluate_alternative_pathways(
    *,
    pathways: Sequence[AlternativePathwayRule],
    jurisdiction: str | None,
    plan_type: str | None,
    dispute_type: str,
    service_date: date | None,
) -> tuple[AlternativePathwayRule | None, list[str]]:
    """Match configured alternative pathways only when jurisdiction and criteria explicitly match."""
    missing: list[str] = []
    ordered = sorted(pathways, key=lambda p: p.priority)
    for pathway in ordered:
        req_plans = {_norm_upper(p) for p in pathway.plan_types if _norm_upper(p)}
        if req_plans:
            if not plan_type or plan_type not in req_plans:
                continue

        req_types = {_norm_upper(t) for t in pathway.dispute_types if _norm_upper(t)}
        if req_types and dispute_type not in req_types:
            continue

        if pathway.min_service_date:
            min_dt = _parse_iso_date(pathway.min_service_date)
            if not service_date or (min_dt and service_date < min_dt):
                continue

        req_jurisdictions = {j.strip().upper() for j in pathway.jurisdictions if j.strip()}
        if req_jurisdictions and "*" not in req_jurisdictions:
            if not jurisdiction:
                missing.append("Service or plan jurisdiction (state) required to evaluate configured state pathway")
                continue
            if jurisdiction not in req_jurisdictions:
                continue

        return pathway, []
    return None, list(dict.fromkeys(missing))


def evaluate_eligibility_pathway(payload: Mapping[str, Any]) -> EligibilityPathwayResult:
    """Execute deterministic PY-07 Eligibility & Pathway determination."""
    request = EligibilityPathwayInput.model_validate(payload)
    rules = load_eligibility_rules(request.eligibility_rules)

    dispute = request.dispute
    claim_nested = dispute.get("claim") if isinstance(dispute.get("claim"), Mapping) else {}
    elig_in = request.eligibility_input if isinstance(request.eligibility_input, Mapping) else {}
    reconciliation = request.reconciliation_result if isinstance(request.reconciliation_result, Mapping) else {}
    validation = request.validation_result if isinstance(request.validation_result, Mapping) else {}
    qpa_result = request.qpa_validation_result if isinstance(request.qpa_validation_result, Mapping) else {}
    payment_val = request.payment_validation_result if isinstance(request.payment_validation_result, Mapping) else {}

    dispute_id = str(dispute.get("id")) if dispute.get("id") else None
    claim_id = str(
        _first_present(elig_in.get("claim_id"), dispute.get("claimId"), dispute.get("claim_id")) or ""
    ) or None

    provider = _first_present(elig_in.get("provider"), dispute.get("provider"))
    payer_name = _first_present(
        elig_in.get("payer"),
        elig_in.get("payer_name"),
        claim_nested.get("payer"),
        claim_nested.get("payerName"),
        dispute.get("payer"),
    )
    plan_id = _first_present(
        elig_in.get("plan_id"),
        elig_in.get("plan_name"),
        claim_nested.get("planId"),
        claim_nested.get("planName"),
        dispute.get("planId"),
    )
    plan_type = _norm_upper(
        _first_present(
            elig_in.get("plan_type"),
            claim_nested.get("planType"),
            dispute.get("planType"),
        )
    )
    network_status = _norm_upper(
        _first_present(
            elig_in.get("network_status"),
            claim_nested.get("networkStatus"),
            dispute.get("networkStatus"),
        )
    )
    jurisdiction = _norm_upper(
        _first_present(
            elig_in.get("jurisdiction"),
            elig_in.get("state"),
            claim_nested.get("jurisdiction"),
            claim_nested.get("state"),
            dispute.get("jurisdiction"),
            dispute.get("state"),
        )
    )
    service_date_raw = _first_present(elig_in.get("service_date"), dispute.get("serviceDate"), claim_nested.get("serviceDate"))
    service_date = _parse_iso_date(service_date_raw)
    dispute_amount = _parse_amount(_first_present(elig_in.get("amount"), dispute.get("amount")))

    dispute_type, is_payment_disagreement, classification_missing = _classify_dispute(
        dispute=dispute,
        claim_nested=claim_nested,
        eligibility_input=elig_in,
        qpa_result=qpa_result,
        payment_result=payment_val,
    )

    coverage_context = {
        "payer": str(payer_name) if payer_name else None,
        "plan_id": str(plan_id) if plan_id else None,
        "plan_type": plan_type,
        "network_status": network_status,
        "jurisdiction": jurisdiction,
        "service_date": service_date.isoformat() if service_date else None,
        "provider": str(provider) if provider else None,
    }

    conditions: list[dict[str, Any]] = []
    failed_conditions: list[dict[str, Any]] = []
    missing_info: list[str] = list(classification_missing)
    exclusions: list[dict[str, Any]] = []
    rule_references: list[dict[str, Any]] = []
    limitations: list[str] = []
    recommended_actions: list[str] = []

    if not provider:
        missing_info.append("Provider identifier / name")
    if not payer_name and not plan_id:
        missing_info.append("Payer or health plan identifier")
    if not plan_type:
        missing_info.append("Health plan coverage type (e.g., ERISA self-funded vs. state-regulated/Medicare/Medicaid)")
    if not service_date:
        missing_info.append("Valid ISO service date (YYYY-MM-DD)")

    norm_approval = normalize_approval_status(
        rules.approval_status,
        default="APPROVED" if rules.provenance == "CONFIGURED" else "UNCONFIGURED",
    )
    as_of_date = _parse_iso_date(
        _first_present(elig_in.get("as_of"), elig_in.get("reference_date"), elig_in.get("evaluation_date"))
    ) or datetime.now(timezone.utc).date()
    win_ok, win_status, win_reason = (
        evaluate_effective_window(
            effective_from=rules.effective_date,
            effective_to=rules.expiration_date,
            as_of=as_of_date,
        )
        if rules.provenance != "NOT_CONFIGURED"
        else (False, "UNCONFIGURED", None)
    )

    config_blocked_reason: str | None = None
    if rules.provenance == "NOT_CONFIGURED" or rules.federal_idr is None:
        config_status = "UNCONFIGURED"
        config_blocked_reason = "No configured Federal IDR or alternative pathway eligibility ruleset is available."
    elif norm_approval != "APPROVED":
        config_status = "PENDING_APPROVAL" if norm_approval in ("PENDING_APPROVAL", "DRAFT") else "UNCONFIGURED"
        config_blocked_reason = f"Eligibility ruleset '{rules.ruleset_id}' has approval_status='{norm_approval}' and awaits authorized approval before execution."
    elif not win_ok:
        config_status = win_status or "INVALID"
        config_blocked_reason = win_reason or "Eligibility ruleset effective date window is not active."
    else:
        config_status = "CONFIGURED"

    inferred_demo = (
        str(rules.approving_authority or "").strip().upper().startswith("SYNTHETIC_DEMO")
        or str(rules.ruleset_version or "").strip().upper().endswith("-DEMO")
        or "SYNTHETIC_DEMO" in str(rules.source_description or "").upper()
    )
    py07_governance = AgentConfigurationGovernance(
        agent_id="PY-07",
        configuration_status=config_status,  # type: ignore[arg-type]
        configuration_name=rules.configuration_name or "Federal IDR & Alternative Pathway Eligibility Policy",
        rule_id=rules.federal_idr.rule_id if rules.federal_idr else rules.ruleset_id,
        rule_version=rules.federal_idr.rule_version if rules.federal_idr else rules.ruleset_version,
        ruleset_version=rules.ruleset_version,
        effective_date=rules.effective_date,
        expiration_date=rules.expiration_date,
        approval_status=norm_approval,
        approving_authority=rules.approving_authority,
        rule_origin="SYNTHETIC_DEMO" if inferred_demo else "PRODUCTION",
        required_reviewer_role="LEGAL_AND_COMPLIANCE",
        source_reference=rules.source_description,
        scope="TENANT" if rules.tenant_id else ("ENVIRONMENT" if rules.provenance == "CONFIGURED" else "UNCONFIGURED"),
        tenant_id=rules.tenant_id,
        environment=rules.environment_scope or os.getenv("APP_ENV", "production") or "production",
        validation_errors=[config_blocked_reason] if config_blocked_reason and config_status in ("EXPIRED", "NOT_YET_EFFECTIVE", "INVALID") else [],
    ).model_dump(mode="json")

    if config_blocked_reason is not None:
        limitations.append(config_blocked_reason)
        missing_info.append(f"Approved active eligibility ruleset (status={config_status})")
        rule_references.append(
            {
                "rule_id": rules.ruleset_id,
                "version": rules.ruleset_version,
                "effective_date": rules.effective_date,
                "expiration_date": rules.expiration_date,
                "approval_status": norm_approval,
                "provenance": rules.provenance if config_status == "UNCONFIGURED" else config_status,
                "source": rules.source_description,
            }
        )
        missing_info = list(dict.fromkeys(missing_info))
        return EligibilityPathwayResult(
            status="UNABLE_TO_DETERMINE",
            review_required=True,
            dispute_id=dispute_id,
            claim_id=claim_id,
            dispute_type=dispute_type,
            is_payment_disagreement=is_payment_disagreement,
            coverage_context=coverage_context,
            federal_idr_eligibility="INDETERMINATE",
            selected_pathway="INDETERMINATE",
            eligibility_conditions=conditions,
            failed_conditions=failed_conditions,
            missing_information=missing_info,
            applicable_exclusions=exclusions,
            rule_references=rule_references,
            explanation=(
                f"Unable to determine eligibility or resolution pathway for dispute type '{dispute_type}': "
                + "; ".join(limitations)
            ),
            confidence=None,
            limitations=limitations,
            recommended_actions=[
                "Configure an active, approved Federal IDR and alternative pathway ruleset before automated routing."
            ],
            upstream_references={
                "py03_status": reconciliation.get("status") if reconciliation else None,
                "py04_status": validation.get("status") if validation else None,
                "py05_status": qpa_result.get("status") if qpa_result else None,
                "py06_status": payment_val.get("status") if payment_val else None,
            },
            executed_at=datetime.now(timezone.utc).isoformat(),
            metadata={
                "ruleset_id": rules.ruleset_id,
                "ruleset_version": rules.ruleset_version,
                "effective_date": rules.effective_date,
                "expiration_date": rules.expiration_date,
                "approval_status": norm_approval,
                "configuration_status": config_status,
                "rule_provenance": rules.provenance,
            },
            configuration_governance=py07_governance,
        )

    fed = rules.federal_idr
    rule_references.append(
        {
            "rule_id": fed.rule_id,
            "version": fed.rule_version,
            "effective_date": fed.effective_date,
            "provenance": rules.provenance,
            "source": fed.authoritative_source,
        }
    )

    # 1. Check hard exclusions first (excluded plan types / excluded service categories / service date cutoff)
    excluded_plans = {_norm_upper(p) for p in fed.excluded_plan_types if _norm_upper(p)}
    if plan_type and plan_type in excluded_plans:
        excl = {
            "code": "EXCLUDED_PLAN_TYPE",
            "value": plan_type,
            "rule_id": fed.rule_id,
            "reason": f"Plan coverage type '{plan_type}' is excluded from Federal IDR under configured rule {fed.rule_id}.",
        }
        exclusions.append(excl)
        failed_conditions.append(excl)
        conditions.append({"condition": "plan_type_not_excluded", "status": "FAILED", "message": excl["reason"]})
    elif plan_type:
        conditions.append({"condition": "plan_type_not_excluded", "status": "PASSED", "message": f"Plan type '{plan_type}' is not excluded."})

    excluded_cats = {_norm_upper(c) for c in fed.excluded_service_categories if _norm_upper(c)}
    if dispute_type in excluded_cats or (network_status and network_status in excluded_cats):
        cat_val = dispute_type if dispute_type in excluded_cats else str(network_status)
        excl = {
            "code": "EXCLUDED_SERVICE_CATEGORY",
            "value": cat_val,
            "rule_id": fed.rule_id,
            "reason": f"Dispute/network category '{cat_val}' is excluded from Federal IDR under configured rule {fed.rule_id}.",
        }
        exclusions.append(excl)
        failed_conditions.append(excl)
        conditions.append({"condition": "service_category_not_excluded", "status": "FAILED", "message": excl["reason"]})
    elif dispute_type != "UNKNOWN":
        conditions.append({"condition": "service_category_not_excluded", "status": "PASSED", "message": "Dispute category is not in configured exclusions."})

    if fed.min_service_date and service_date:
        min_dt = _parse_iso_date(fed.min_service_date)
        if min_dt and service_date < min_dt:
            fail = {
                "code": "SERVICE_DATE_BEFORE_EFFECTIVE_DATE",
                "value": service_date.isoformat(),
                "rule_id": fed.rule_id,
                "reason": f"Service date {service_date.isoformat()} precedes minimum Federal IDR effective date {min_dt.isoformat()}.",
            }
            failed_conditions.append(fail)
            conditions.append({"condition": "service_date_effective", "status": "FAILED", "message": fail["reason"]})
        else:
            conditions.append({"condition": "service_date_effective", "status": "PASSED", "message": "Service date satisfies rule effective date."})

    # 2. Evaluate positive Federal IDR criteria
    eligible_types = {_norm_upper(t) for t in fed.eligible_dispute_types if _norm_upper(t)}
    if dispute_type == "UNKNOWN":
        conditions.append({"condition": "dispute_type_eligible", "status": "INDETERMINATE", "message": "Dispute type could not be classified."})
    elif dispute_type not in eligible_types:
        fail = {
            "code": "DISPUTE_TYPE_NOT_ELIGIBLE",
            "value": dispute_type,
            "rule_id": fed.rule_id,
            "reason": f"Dispute type '{dispute_type}' does not qualify for Federal IDR under {fed.rule_id}.",
        }
        failed_conditions.append(fail)
        conditions.append({"condition": "dispute_type_eligible", "status": "FAILED", "message": fail["reason"]})
    else:
        conditions.append({"condition": "dispute_type_eligible", "status": "PASSED", "message": f"Dispute type '{dispute_type}' is eligible for Federal IDR."})

    eligible_plans = {_norm_upper(p) for p in fed.eligible_plan_types if _norm_upper(p)}
    if not plan_type:
        conditions.append({"condition": "plan_type_eligible", "status": "INDETERMINATE", "message": "Coverage plan type is missing."})
    elif plan_type not in eligible_plans:
        fail = {
            "code": "PLAN_TYPE_NOT_FEDERAL_IDR_ELIGIBLE",
            "value": plan_type,
            "rule_id": fed.rule_id,
            "reason": f"Plan type '{plan_type}' is not covered by Federal IDR under {fed.rule_id}.",
        }
        failed_conditions.append(fail)
        conditions.append({"condition": "plan_type_eligible", "status": "FAILED", "message": fail["reason"]})
    else:
        conditions.append({"condition": "plan_type_eligible", "status": "PASSED", "message": f"Plan type '{plan_type}' is eligible for Federal IDR."})

    if fed.require_non_zero_dispute_amount:
        if dispute_amount is None:
            missing_info.append("Valid non-zero disputed amount")
            conditions.append({"condition": "dispute_amount_positive", "status": "INDETERMINATE", "message": "Disputed amount is missing."})
        elif dispute_amount <= 0:
            fail = {
                "code": "NON_POSITIVE_DISPUTE_AMOUNT",
                "value": format(dispute_amount, "f"),
                "rule_id": fed.rule_id,
                "reason": "Disputed amount must be greater than zero for IDR eligibility.",
            }
            failed_conditions.append(fail)
            conditions.append({"condition": "dispute_amount_positive", "status": "FAILED", "message": fail["reason"]})
        else:
            conditions.append({"condition": "dispute_amount_positive", "status": "PASSED", "message": f"Disputed amount (${dispute_amount:.2f}) is positive."})

    if not provider or (not payer_name and not plan_id):
        conditions.append({"condition": "parties_identified", "status": "INDETERMINATE", "message": "Provider or payer/plan identification is missing."})
    else:
        conditions.append({"condition": "parties_identified", "status": "PASSED", "message": "Provider and payer/plan context identified."})

    # 3. Check alternative pathways when Federal IDR failed or has exclusions
    matched_alt, alt_missing = _evaluate_alternative_pathways(
        pathways=rules.alternative_pathways,
        jurisdiction=jurisdiction,
        plan_type=plan_type,
        dispute_type=dispute_type,
        service_date=service_date,
    )

    # 4. Upstream review signals (PY-03, PY-04, PY-05, PY-06)
    upstream_review_flags: list[str] = []
    if reconciliation and reconciliation.get("status") in ("DISCREPANCIES_FOUND", "INVALID_DATA", "DOCUMENT_REVIEW_REQUIRED"):
        upstream_review_flags.append(f"PY-03 ({reconciliation.get('status')})")
    if validation and (validation.get("is_valid") is False or validation.get("status") in ("INVALID", "CONFLICTS_DETECTED")):
        upstream_review_flags.append(f"PY-04 ({validation.get('status')})")
    if qpa_result and qpa_result.get("status") == "FLAGGED":
        upstream_review_flags.append("PY-05 (FLAGGED)")
    if payment_val and payment_val.get("status") == "FAILED":
        upstream_review_flags.append("PY-06 (FAILED)")

    missing_info = list(dict.fromkeys(missing_info))

    # Determine final outcome cleanly
    if matched_alt is not None and (failed_conditions or exclusions):
        status = "ALTERNATIVE_PATHWAY"
        federal_idr_eligibility = "INELIGIBLE"
        selected_pathway = matched_alt.pathway_id
        rule_references.append(
            {
                "rule_id": matched_alt.pathway_id,
                "version": rules.ruleset_version,
                "provenance": rules.provenance,
                "source": matched_alt.rule_reference,
            }
        )
        explanation = (
            f"Dispute is ineligible for Federal IDR ({'; '.join(f['reason'] for f in failed_conditions)}), "
            f"but qualifies for configured alternative pathway '{matched_alt.pathway_name}' "
            f"({matched_alt.pathway_id}) under {matched_alt.rule_reference}."
        )
        recommended_actions.append(f"Route dispute to alternative pathway: {matched_alt.pathway_name}.")
    elif failed_conditions or exclusions:
        # Check if an alternative pathway couldn't be evaluated solely due to missing jurisdiction
        if alt_missing and not exclusions:
            missing_info.extend(alt_missing)
            missing_info = list(dict.fromkeys(missing_info))
            status = "UNABLE_TO_DETERMINE"
            federal_idr_eligibility = "INDETERMINATE"
            selected_pathway = "INDETERMINATE"
            explanation = (
                f"Federal IDR criteria were not met ({'; '.join(f['reason'] for f in failed_conditions)}), "
                f"and configured state/alternative pathways could not be evaluated due to missing: {'; '.join(alt_missing)}."
            )
            recommended_actions.append("Supply missing jurisdiction information to evaluate configured alternative pathways.")
        else:
            status = "INELIGIBLE"
            federal_idr_eligibility = "INELIGIBLE"
            selected_pathway = "NON_IDR_DISPUTE" if is_payment_disagreement is False else "NOT_ELIGIBLE_FOR_IDR"
            explanation = (
                f"Dispute ({dispute_type}) is ineligible for Federal IDR: "
                + "; ".join(f["reason"] for f in failed_conditions)
                + ". No configured alternative pathway matched."
            )
            recommended_actions.append("Do not route to Federal IDR; handle via standard payer resolution or denial appeal.")
    elif missing_info:
        status = "UNABLE_TO_DETERMINE"
        federal_idr_eligibility = "INDETERMINATE"
        selected_pathway = "INDETERMINATE"
        explanation = (
            f"Unable to complete eligibility determination for dispute ({dispute_type}) because required information is missing: "
            + "; ".join(missing_info)
            + "."
        )
        recommended_actions.append("Obtain missing coverage, party, and dispute classification details before routing.")
    elif upstream_review_flags:
        status = "NEEDS_REVIEW"
        federal_idr_eligibility = "PENDING_REVIEW"
        selected_pathway = "REVIEW_REQUIRED"
        limitations.append(f"Upstream agent findings require human confirmation: {', '.join(upstream_review_flags)}.")
        explanation = (
            "Configured Federal IDR eligibility rules pass on supplied fields, "
            f"but human review is required due to upstream findings ({', '.join(upstream_review_flags)})."
        )
        recommended_actions.append("Resolve upstream reconciliation/validation/QPA/payment discrepancies prior to pathway commitment.")
    else:
        status = "ELIGIBLE"
        federal_idr_eligibility = "ELIGIBLE"
        selected_pathway = "FEDERAL_IDR"
        explanation = (
            f"Dispute ({dispute_type}, plan type '{plan_type}') satisfies all configured Federal IDR eligibility "
            f"conditions under {fed.rule_id} ({fed.rule_version}) with no exclusions."
        )
        recommended_actions.append("Proceed with Pre-IDR open negotiation and Federal IDR readiness workflow if unresolved.")

    passed_count = sum(1 for c in conditions if c.get("status") == "PASSED")
    confidence = round(passed_count / len(conditions), 2) if conditions and status != "UNABLE_TO_DETERMINE" else None

    result = EligibilityPathwayResult(
        status=status,
        review_required=status != "ELIGIBLE",
        dispute_id=dispute_id,
        claim_id=claim_id,
        dispute_type=dispute_type,
        is_payment_disagreement=is_payment_disagreement,
        coverage_context=coverage_context,
        federal_idr_eligibility=federal_idr_eligibility,
        selected_pathway=selected_pathway,
        eligibility_conditions=conditions,
        failed_conditions=failed_conditions,
        missing_information=missing_info,
        applicable_exclusions=exclusions,
        rule_references=rule_references,
        explanation=explanation,
        confidence=confidence,
        limitations=limitations,
        recommended_actions=list(dict.fromkeys(recommended_actions)),
        upstream_references={
            "py03_status": reconciliation.get("status") if reconciliation else None,
            "py04_status": validation.get("status") if validation else None,
            "py05_status": qpa_result.get("status") if qpa_result else None,
            "py06_status": payment_val.get("status") if payment_val else None,
        },
        executed_at=datetime.now(timezone.utc).isoformat(),
        metadata={
            "ruleset_id": rules.ruleset_id,
            "ruleset_version": rules.ruleset_version,
            "effective_date": rules.effective_date,
            "expiration_date": rules.expiration_date,
            "approval_status": norm_approval,
            "configuration_status": config_status,
            "rule_provenance": rules.provenance,
        },
        configuration_governance=py07_governance,
    )
    return decimal_safe_json_value(result.model_dump(mode="python"))  # type: ignore[return-value]
