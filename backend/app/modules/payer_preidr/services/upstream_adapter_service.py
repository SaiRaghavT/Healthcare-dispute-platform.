"""Adapters translating target workflow state into source PY-11/12/13/15/16 contracts."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from backend.app.modules.payer_preidr.agents.py11_batching import run_py11
from backend.app.modules.payer_preidr.agents.py11_batching.schemas import (
    BatchAssessmentRequest,
    BatchAssessmentResponse,
    BatchingConfig,
    FactAvailability,
    FactValue,
    LineItem,
)
from backend.app.modules.payer_preidr.agents.py12_financial_exposure import run_py12
from backend.app.modules.payer_preidr.agents.py12_financial_exposure.schemas import (
    ClaimFinancials,
    FinancialAssessmentRequest,
    FinancialAssessmentResponse,
    MoneyEntry,
    PY12Config,
)
from backend.app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from backend.app.modules.payer_preidr.agents.py13_dispute_triage.schemas import (
    EvidenceContext,
    OperationalContext,
    PY13Config,
    TriageAssessmentRequest,
    TriageAssessmentResponse,
)
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import (
    NegotiationAssessmentRequest,
    NegotiationAssessmentResponse,
    PY15Config,
    SimilarDisputeContext,
)
from backend.app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from backend.app.modules.payer_preidr.agents.py16_idr_readiness.schemas import (
    ApprovalRequirement,
    ApprovalStatus,
    EvidenceItem,
    EvidenceStatus,
    PY16Config,
    PY16Request,
)
from backend.app.modules.payer_preidr.schemas.upstream_contracts import (
    DeadlineAssessmentResponse,
    DeadlineAssessmentStatus,
    DeadlineEventType,
    DeadlineResult,
    DeadlineStatus,
    EligibilityAssessmentResponse,
    EligibilityStatus,
    QPAFinding,
    QPAValidationOutput,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    FinancialAmountError,
    decimal_safe_json_value,
    parse_financial_amount,
)
from backend.app.modules.payer_preidr.services.rule_configuration_service import (
    resolve_runtime_agent_config,
)


def _load_env_or_override_json(
    override: Mapping[str, Any] | None,
    env_var: str,
    *,
    agent_id: str | None = None,
    state: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    if agent_id and state is not None:
        return resolve_runtime_agent_config(
            agent_id,
            explicit_override=override,
            checkpoint_snapshot=state.get("rule_configuration_snapshot") if isinstance(state.get("rule_configuration_snapshot"), Mapping) else None,
            organization_id=str(state["organization_id"]) if state.get("organization_id") else None,
        )
    if isinstance(override, Mapping):
        return dict(override)
    raw = os.getenv(env_var)
    if raw and raw.strip():
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError(f"{env_var} must be a JSON object.")
        return parsed
    return None


def _stable_uuid(seed: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"preidr:{seed}")


def _parse_iso_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = date.fromisoformat(raw[:10])
        return parsed
    except ValueError:
        return None


def _parse_iso_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        iso_val = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        try:
            dt = datetime.fromisoformat(iso_val)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            parsed_d = _parse_iso_date(raw)
            if parsed_d:
                return datetime.combine(parsed_d, datetime.min.time(), tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _safe_decimal(value: Any) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()) or isinstance(value, bool):
        return None
    try:
        return parse_financial_amount(value, allow_negative=False)
    except FinancialAmountError:
        return None


def _fact(value: Any, source_ref: str) -> FactValue:
    if value is None or (isinstance(value, str) and not value.strip()):
        return FactValue(availability=FactAvailability.MISSING)
    return FactValue(
        value=str(value) if not isinstance(value, date) else value,
        availability=FactAvailability.AVAILABLE,
        source_reference=source_ref,
    )


def to_py05_contract(
    dispute: Mapping[str, Any],
    qpa_result: Mapping[str, Any] | None,
) -> QPAValidationOutput | None:
    if not isinstance(qpa_result, Mapping):
        return None
    claim_number = str(
        qpa_result.get("claim_id") or dispute.get("claimId") or dispute.get("id") or "UNKNOWN"
    )
    status_map = {
        "VALIDATED": "pass",
        "FLAGGED": "fail",
        "UNABLE_TO_VALIDATE": "unknown",
        "NEEDS_REVIEW": "fail",
    }
    raw_status = str(qpa_result.get("status") or "UNABLE_TO_VALIDATE").upper()
    mapped_status = status_map.get(raw_status, "unknown")
    validated_qpa = (
        _safe_decimal(qpa_result.get("validated_qpa"))
        if mapped_status == "pass"
        else None
    )
    findings = [
        QPAFinding(
            code=str(d.get("code") or "QPA_DISCREPANCY"),
            status="fail" if mapped_status == "fail" else "unknown",
            message=str(d.get("message") or "QPA discrepancy recorded."),
        )
        for d in (qpa_result.get("discrepancies") or [])
        if isinstance(d, Mapping)
    ]
    meth_ref = qpa_result.get("methodology_reference")
    rule_ver = (
        str(meth_ref.get("rule_version") or meth_ref.get("methodology_id") or "py05-qpa-v1")
        if isinstance(meth_ref, Mapping)
        else "py05-qpa-v1"
    )
    return QPAValidationOutput(
        status=mapped_status,  # type: ignore[arg-type]
        claim_number=claim_number,
        validated_qpa=validated_qpa,
        findings=findings,
        human_review_required=bool(qpa_result.get("review_required", mapped_status != "pass")),
        rule_version=rule_ver[:64] or "py05-qpa-v1",
    )


def to_py07_contract(
    dispute_id: str,
    eligibility_result: Mapping[str, Any] | None,
) -> EligibilityAssessmentResponse | None:
    if not isinstance(eligibility_result, Mapping):
        return None
    raw_status = str(eligibility_result.get("status") or "UNABLE_TO_DETERMINE").upper()
    status_map = {
        "ELIGIBLE": EligibilityStatus.PASS,
        "INELIGIBLE": EligibilityStatus.FAIL,
        "ALTERNATIVE_PATHWAY": EligibilityStatus.FAIL,
        "UNABLE_TO_DETERMINE": EligibilityStatus.UNKNOWN,
        "NEEDS_REVIEW": EligibilityStatus.UNKNOWN,
    }
    mapped_status = status_map.get(raw_status, EligibilityStatus.UNKNOWN)
    fed_elig = str(eligibility_result.get("federal_idr_eligibility") or "").upper()
    potential = True if fed_elig == "ELIGIBLE" else (False if fed_elig == "INELIGIBLE" else None)
    meta = eligibility_result.get("metadata")
    ruleset_ver = (
        str(meta.get("ruleset_version") or "py07-v1")
        if isinstance(meta, Mapping)
        else "py07-v1"
    )
    rule_refs = [
        str(r.get("rule_id"))
        for r in (eligibility_result.get("rule_references") or [])
        if isinstance(r, Mapping) and r.get("rule_id")
    ]
    return EligibilityAssessmentResponse(
        dispute_id=dispute_id,
        assessment_id=_stable_uuid(f"py07:{dispute_id}"),
        correlation_id=str(dispute_id),
        assessment_status=mapped_status,
        potential_federal_idr_eligibility=potential,
        human_review_required=bool(eligibility_result.get("review_required", mapped_status != EligibilityStatus.PASS)),
        rule_references=rule_refs,
        missing_information=[str(m) for m in (eligibility_result.get("missing_information") or [])],
        ruleset_version=ruleset_ver,
        assessment_timestamp=_parse_iso_datetime(eligibility_result.get("executed_at")),
    )


def to_py08_contract(
    dispute_id: str,
    deadline_result: Mapping[str, Any] | None,
) -> DeadlineAssessmentResponse | None:
    if not isinstance(deadline_result, Mapping):
        return None
    raw_status = str(deadline_result.get("status") or "UNABLE_TO_CALCULATE").upper()
    overall_map = {
        "COMPLETED": DeadlineAssessmentStatus.ON_TRACK,
        "NEEDS_ATTENTION": DeadlineAssessmentStatus.RISK,
        "OVERDUE": DeadlineAssessmentStatus.RISK,
        "UNABLE_TO_CALCULATE": DeadlineAssessmentStatus.UNKNOWN,
        "NEEDS_REVIEW": DeadlineAssessmentStatus.UNKNOWN,
    }
    overall = overall_map.get(raw_status, DeadlineAssessmentStatus.UNKNOWN)
    dl_status_map = {
        "UPCOMING": DeadlineStatus.ON_TRACK,
        "COMPLETED": DeadlineStatus.ON_TRACK,
        "DUE_SOON": DeadlineStatus.APPROACHING,
        "OVERDUE": DeadlineStatus.OVERDUE,
        "NOT_APPLICABLE": DeadlineStatus.NOT_APPLICABLE,
        "UNABLE_TO_CALCULATE": DeadlineStatus.UNKNOWN,
    }
    mapped_items: list[DeadlineResult] = []
    for item in deadline_result.get("deadlines") or []:
        if not isinstance(item, Mapping):
            continue
        item_status = dl_status_map.get(str(item.get("status") or "").upper(), DeadlineStatus.UNKNOWN)
        method = str(item.get("calculation_method") or "").upper()
        raw_event = str(item.get("trigger_event") or "custom")
        try:
            trigger_event = DeadlineEventType(raw_event)
            event_review_codes = []
        except ValueError:
            # CRM may retain a business-specific event label. Preserve it in
            # the explanation without weakening the canonical event enum.
            trigger_event = DeadlineEventType.CUSTOM
            event_review_codes = ["crm_custom_trigger_requires_review"]
        explanation = str(item.get("explanation") or "Deadline evaluated by PY-08.")
        if event_review_codes:
            explanation += f" CRM source trigger: {raw_event}."
        mapped_items.append(
            DeadlineResult(
                rule_id=str(item.get("rule_id") or "") or None,
                rule_version=str(item.get("rule_version") or "") or None,
                status=item_status,
                triggering_event=trigger_event,
                trigger_date=_parse_iso_date(item.get("trigger_date")),
                calculated_due_date=_parse_iso_date(item.get("due_date")),
                days_remaining=item.get("remaining_days"),
                days_overdue=item.get("overdue_days"),
                day_count_basis="business_days" if method == "BUSINESS_DAYS" else "calendar_days",
                calculation_explanation=explanation,
                human_review_required=bool(event_review_codes or item.get("status") in ("OVERDUE", "DUE_SOON", "UNABLE_TO_CALCULATE")),
                review_reason_codes=event_review_codes,
            )
        )
    meta = deadline_result.get("metadata")
    ruleset_ver = (
        str(meta.get("ruleset_version") or "py08-v1")
        if isinstance(meta, Mapping)
        else "py08-v1"
    )
    risk_flags = [
        str(f.get("code"))
        for f in (deadline_result.get("compliance_findings") or [])
        if isinstance(f, Mapping) and f.get("code")
    ]
    return DeadlineAssessmentResponse(
        dispute_id=dispute_id,
        assessment_id=_stable_uuid(f"py08:{dispute_id}"),
        correlation_id=str(dispute_id),
        overall_assessment_status=overall,
        deadline_results=mapped_items,
        compliance_risk_flags=risk_flags,
        human_review_required=bool(deadline_result.get("review_required", overall != DeadlineAssessmentStatus.ON_TRACK)),
        assessment_timestamp=_parse_iso_datetime(deadline_result.get("executed_at")),
        ruleset_version=ruleset_ver,
        software_version="py08-integrated",
    )


def _resolve_dispute_id(dispute: Mapping[str, Any]) -> str:
    return str(dispute.get("id") or dispute.get("dispute_id") or "PD-UNASSIGNED")


def run_py11_for_workflow(state: Mapping[str, Any]) -> dict[str, Any]:
    dispute = dict(state.get("dispute") or {})
    dispute_id = _resolve_dispute_id(dispute)
    custom = state.get("batching_input") if isinstance(state.get("batching_input"), Mapping) else {}
    config_raw = _load_env_or_override_json(state.get("batching_config"), "PREIDR_PY11_CONFIG_JSON", agent_id="PY-11", state=state)

    service_date = _parse_iso_date(dispute.get("serviceDate"))
    claim_ref = dispute.get("claimId") or dispute.get("claim_id")
    default_line_item = LineItem(
        line_item_id=str(claim_ref or f"{dispute_id}-LINE-1"),
        provider_id=_fact(dispute.get("provider"), "py01.dispute.provider"),
        service_date=FactValue(
            value=service_date,
            availability=FactAvailability.AVAILABLE if service_date else FactAvailability.MISSING,
            source_reference="py01.dispute.serviceDate" if service_date else None,
        ),
        claim_reference=_fact(claim_ref, "py01.dispute.claimId"),
    )
    base_payload: dict[str, Any] = {
        "dispute_id": dispute_id,
        "correlation_id": str(state.get("workflow_id") or dispute_id),
        "line_items": [default_line_item],
        "py07_context": dict(state["eligibility_pathway_result"]) if isinstance(state.get("eligibility_pathway_result"), Mapping) else None,
        "py08_context": dict(state["deadline_compliance_result"]) if isinstance(state.get("deadline_compliance_result"), Mapping) else None,
        "py05_qpa_context": dict(state["qpa_validation_result"]) if isinstance(state.get("qpa_validation_result"), Mapping) else None,
    }
    req = BatchAssessmentRequest.model_validate({**base_payload, **dict(custom)})
    cfg = BatchingConfig.model_validate(config_raw) if config_raw else None
    resp = run_py11(req, cfg)
    return decimal_safe_json_value(resp.model_dump(mode="json"))


def run_py12_for_workflow(state: Mapping[str, Any]) -> dict[str, Any]:
    dispute = dict(state.get("dispute") or {})
    dispute_id = _resolve_dispute_id(dispute)
    custom = state.get("financial_input") if isinstance(state.get("financial_input"), Mapping) else {}
    config_raw = _load_env_or_override_json(state.get("financial_config"), "PREIDR_PY12_CONFIG_JSON", agent_id="PY-12", state=state)

    paid = _safe_decimal(dispute.get("paidAmount"))
    init_pay = (
        MoneyEntry(
            entry_id="py01-initial-payment",
            amount=paid,
            currency="USD",
            source_reference="py01.dispute.paidAmount",
        )
        if paid is not None
        else None
    )
    disputed_amt = _safe_decimal(dispute.get("amount"))
    base_payload: dict[str, Any] = {
        "dispute_id": dispute_id,
        "correlation_id": str(state.get("workflow_id") or dispute_id),
        "tenant_reference": str(state.get("organization_id")) if state.get("organization_id") else None,
        "financials": ClaimFinancials(
            currency="USD",
            billed_amount=_safe_decimal(dispute.get("billedAmount")),
            allowed_amount=_safe_decimal(dispute.get("allowedAmount")),
            disputed_amount=disputed_amt,
            remaining_disputed_amount=disputed_amt,
            initial_payment=init_pay,
            source_references=["py01.dispute"],
        ),
        "py05_qpa_validation": dict(state["qpa_validation_result"]) if isinstance(state.get("qpa_validation_result"), Mapping) else None,
        "py07_eligibility": dict(state["eligibility_pathway_result"]) if isinstance(state.get("eligibility_pathway_result"), Mapping) else None,
        "py08_deadline": dict(state["deadline_compliance_result"]) if isinstance(state.get("deadline_compliance_result"), Mapping) else None,
        "py11_batching": dict(state["batching_result"]) if isinstance(state.get("batching_result"), Mapping) else None,
    }
    req = FinancialAssessmentRequest.model_validate({**base_payload, **dict(custom)})
    cfg = PY12Config.model_validate(config_raw) if config_raw else None
    resp = run_py12(req, cfg)
    return decimal_safe_json_value(resp.model_dump(mode="json"))


def run_py13_for_workflow(state: Mapping[str, Any]) -> dict[str, Any]:
    dispute = dict(state.get("dispute") or {})
    dispute_id = _resolve_dispute_id(dispute)
    custom = state.get("triage_input") if isinstance(state.get("triage_input"), Mapping) else {}
    config_raw = _load_env_or_override_json(state.get("triage_config"), "PREIDR_PY13_CONFIG_JSON", agent_id="PY-13", state=state)

    py11_resp = BatchAssessmentResponse.model_validate(state["batching_result"]) if isinstance(state.get("batching_result"), Mapping) else None
    py12_resp = FinancialAssessmentResponse.model_validate(state["financial_exposure_result"]) if isinstance(state.get("financial_exposure_result"), Mapping) else None
    ev_raw = state.get("evidence_readiness_result")
    ev_ctx = None
    if isinstance(ev_raw, Mapping):
        avail = list(ev_raw.get("available_evidence") or [])
        missing_ev = list(ev_raw.get("missing_evidence") or [])
        req_cnt = len(avail) + len(missing_ev)
        ev_ctx = EvidenceContext(
            required_count=req_cnt,
            available_count=len(avail),
            missing_references=[str(x) for x in missing_ev],
            verification_status=str(ev_raw.get("readiness_status") or "UNKNOWN"),
        )
    base_payload: dict[str, Any] = {
        "dispute_id": dispute_id,
        "correlation_id": str(state.get("workflow_id") or dispute_id),
        "claim_number": str(dispute.get("claimId") or "") or None,
        "provider_id": str(dispute.get("provider") or "") or None,
        "tenant_reference": str(state.get("organization_id")) if state.get("organization_id") else None,
        "dispute_status": str(dispute.get("status") or "") or None,
        "py05_qpa_context": to_py05_contract(dispute, state.get("qpa_validation_result")),
        "py07_eligibility_context": to_py07_contract(dispute_id, state.get("eligibility_pathway_result")),
        "py08_deadline_context": to_py08_contract(dispute_id, state.get("deadline_compliance_result")),
        "py11_batching_context": py11_resp,
        "py12_financial_context": py12_resp,
        "evidence": ev_ctx,
        "operational": OperationalContext(
            workflow_status=str(state.get("workflow_status") or "RUNNING"),
            manual_review_required=bool(
                (isinstance(state.get("payment_validation_result"), Mapping) and state["payment_validation_result"].get("review_required"))
                or (isinstance(ev_raw, Mapping) and ev_raw.get("review_required"))
            ),
        ),
        "source_references": ["py01.dispute", "py05", "py07", "py08", "py09", "py11", "py12"],
    }
    req = TriageAssessmentRequest.model_validate({**base_payload, **dict(custom)})
    cfg = PY13Config.model_validate(config_raw) if config_raw else None
    resp = run_py13(req, cfg)
    return decimal_safe_json_value(resp.model_dump(mode="json"))


def to_py14_contract(
    similar_result: Mapping[str, Any] | None,
    *,
    organization_id: str | None = None,
) -> SimilarDisputeContext | None:
    """Safely translate PY-14 similar_dispute_result into PY-15 SimilarDisputeContext."""
    if not isinstance(similar_result, Mapping):
        return None
    raw_status = str(similar_result.get("status") or "").strip().upper()
    if raw_status not in ("MATCHES_FOUND", "INSUFFICIENT_DATA"):
        return None
    matches = similar_result.get("similar_disputes")
    match_list = [item for item in matches if isinstance(item, Mapping)] if isinstance(matches, Sequence) and not isinstance(matches, (str, bytes)) else []
    scores = similar_result.get("similarity_scores")
    top_score: Decimal | None = None
    if isinstance(scores, Sequence) and not isinstance(scores, (str, bytes)) and scores:
        top_score = _safe_decimal(scores[0])
    elif match_list and match_list[0].get("similarity_score") is not None:
        top_score = _safe_decimal(match_list[0].get("similarity_score"))

    outcomes: list[str] = []
    settlement_amounts: list[Decimal] = []
    for item in match_list:
        outcome_val = item.get("resolution_outcome") or item.get("outcome") or item.get("status")
        if isinstance(outcome_val, str) and outcome_val.strip():
            outcomes.append(outcome_val.strip())
        for amt_key in ("settlement_amount", "agreed_amount", "amount"):
            amt = _safe_decimal(item.get(amt_key))
            if amt is not None:
                settlement_amounts.append(amt)
                break

    def _str_list(val: Any) -> list[str]:
        if not isinstance(val, Sequence) or isinstance(val, (str, bytes)):
            return []
        return [str(x).strip() for x in val if isinstance(x, str) and x.strip()]

    expl = similar_result.get("similarity_explanation")
    rationale = str(expl.get("similarity_rationale")).strip() if isinstance(expl, Mapping) and expl.get("similarity_rationale") else None
    summary = str(similar_result.get("historical_resolution_summary")).strip() if similar_result.get("historical_resolution_summary") else None
    try:
        return SimilarDisputeContext(
            status=raw_status,  # type: ignore[arg-type]
            match_count=len(match_list),
            top_similarity_score=top_score,
            historical_outcomes=list(dict.fromkeys(outcomes)),
            settlement_amounts=settlement_amounts,
            pattern_categories=_str_list(similar_result.get("pattern_categories")),
            recurring_issues=_str_list(similar_result.get("recurring_issues")),
            matching_attributes=_str_list(similar_result.get("matching_attributes")),
            historical_resolution_summary=summary,
            similarity_rationale=rationale,
            review_required=bool(similar_result.get("review_required", False)),
            tenant_reference=organization_id,
        )
    except Exception:
        return None


def run_py15_for_workflow(state: Mapping[str, Any]) -> dict[str, Any]:
    dispute = dict(state.get("dispute") or {})
    dispute_id = _resolve_dispute_id(dispute)
    custom = state.get("negotiation_input") if isinstance(state.get("negotiation_input"), Mapping) else {}
    config_raw = _load_env_or_override_json(state.get("negotiation_config"), "PREIDR_PY15_CONFIG_JSON", agent_id="PY-15", state=state)

    py11_resp = BatchAssessmentResponse.model_validate(state["batching_result"]) if isinstance(state.get("batching_result"), Mapping) else None
    py12_resp = FinancialAssessmentResponse.model_validate(state["financial_exposure_result"]) if isinstance(state.get("financial_exposure_result"), Mapping) else None
    py13_resp = TriageAssessmentResponse.model_validate(state["dispute_triage_result"]) if isinstance(state.get("dispute_triage_result"), Mapping) else None
    tenant_ref = str(state.get("organization_id")) if state.get("organization_id") else None
    py14_ctx = to_py14_contract(state.get("similar_dispute_result"), organization_id=tenant_ref)
    base_payload: dict[str, Any] = {
        "dispute_id": dispute_id,
        "correlation_id": str(state.get("workflow_id") or dispute_id),
        "claim_number": str(dispute.get("claimId") or "") or None,
        "provider_id": str(dispute.get("provider") or "") or None,
        "tenant_reference": tenant_ref,
        "py05_qpa_context": to_py05_contract(dispute, state.get("qpa_validation_result")),
        "py07_eligibility_context": to_py07_contract(dispute_id, state.get("eligibility_pathway_result")),
        "py08_deadline_context": to_py08_contract(dispute_id, state.get("deadline_compliance_result")),
        "py11_batching_context": py11_resp,
        "py12_financial_context": py12_resp,
        "py13_triage_context": py13_resp,
        "py14_similar_dispute_context": py14_ctx,
    }
    req = NegotiationAssessmentRequest.model_validate({**base_payload, **dict(custom)})
    cfg = PY15Config.model_validate(config_raw) if config_raw else None
    resp = run_py15(req, cfg)
    return decimal_safe_json_value(resp.model_dump(mode="json"))


def run_py16_for_workflow(state: Mapping[str, Any]) -> dict[str, Any]:
    dispute = dict(state.get("dispute") or {})
    dispute_id = _resolve_dispute_id(dispute)
    custom = state.get("readiness_input") if isinstance(state.get("readiness_input"), Mapping) else {}
    config_raw = _load_env_or_override_json(state.get("readiness_config"), "PREIDR_PY16_CONFIG_JSON", agent_id="PY-16", state=state)

    py11_resp = BatchAssessmentResponse.model_validate(state["batching_result"]) if isinstance(state.get("batching_result"), Mapping) else None
    py12_resp = FinancialAssessmentResponse.model_validate(state["financial_exposure_result"]) if isinstance(state.get("financial_exposure_result"), Mapping) else None
    py13_resp = TriageAssessmentResponse.model_validate(state["dispute_triage_result"]) if isinstance(state.get("dispute_triage_result"), Mapping) else None
    py15_resp = NegotiationAssessmentResponse.model_validate(state["negotiation_strategy_result"]) if isinstance(state.get("negotiation_strategy_result"), Mapping) else None
    evidence_items: list[EvidenceItem] = []
    ev_raw = state.get("evidence_readiness_result")
    if isinstance(ev_raw, Mapping):
        for ev in ev_raw.get("available_evidence") or []:
            if isinstance(ev, Mapping):
                evidence_items.append(
                    EvidenceItem(
                        evidence_type=str(ev.get("document_type") or "EVIDENCE"),
                        status=EvidenceStatus.AVAILABLE,
                        reference=str(ev.get("filename") or ev.get("document_id") or "") or None,
                        source="PY-09",
                    )
                )
        for miss in ev_raw.get("missing_evidence") or []:
            evidence_items.append(
                EvidenceItem(
                    evidence_type=str(miss),
                    status=EvidenceStatus.UNAVAILABLE,
                    source="PY-09",
                )
            )
    approvals: list[ApprovalRequirement] = []
    rev_raw = state.get("review_lifecycle")
    if isinstance(rev_raw, Mapping) and rev_raw:
        rev_status = str(rev_raw.get("status") or "").strip().upper()
        approved = bool(rev_raw.get("human_approved")) and rev_status != "REJECTED"
        approval_state = (
            ApprovalStatus.REJECTED
            if rev_status == "REJECTED"
            else (ApprovalStatus.APPROVED if approved else ApprovalStatus.PENDING)
        )
        reviewer = rev_raw.get("current_reviewer") or rev_raw.get("decided_by")
        decided_at = rev_raw.get("approval_timestamp") or rev_raw.get("decided_at") or rev_raw.get("last_action_timestamp")
        approvals.append(
            ApprovalRequirement(
                approval_id="human-review-lifecycle",
                description="Human Pre-IDR reviewer lifecycle sign-off",
                status=approval_state,
                approved_by=(str(reviewer or "") or None) if approved else None,
                approved_at=_parse_iso_datetime(decided_at) if approved and decided_at else None,
            )
        )
    else:
        approvals.append(
            ApprovalRequirement(
                approval_id="human-review-lifecycle",
                description="Human Pre-IDR reviewer lifecycle sign-off",
                status=ApprovalStatus.PENDING,
            )
        )
    base_payload: dict[str, Any] = {
        "dispute_id": dispute_id,
        "correlation_id": str(state.get("workflow_id") or dispute_id),
        "py05_qpa_result": to_py05_contract(dispute, state.get("qpa_validation_result")),
        "py07_eligibility_result": to_py07_contract(dispute_id, state.get("eligibility_pathway_result")),
        "py08_deadline_result": to_py08_contract(dispute_id, state.get("deadline_compliance_result")),
        "py11_batching_result": py11_resp,
        "py12_financial_result": py12_resp,
        "py13_triage_result": py13_resp,
        "py15_negotiation_result": py15_resp,
        "evidence": evidence_items,
        "approvals": approvals,
    }
    req = PY16Request.model_validate({**base_payload, **dict(custom)})
    cfg = PY16Config.model_validate(config_raw) if config_raw else None
    resp = run_py16(req, cfg)
    return decimal_safe_json_value(resp.model_dump(mode="json"))
