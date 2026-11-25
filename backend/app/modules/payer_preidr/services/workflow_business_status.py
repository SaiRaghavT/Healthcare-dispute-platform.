from collections.abc import Mapping
from typing import Any


_AGENT_OUTPUTS = {
    "PY-01": "dispute",
    "PY-02": "document_result",
    "PY-03": "reconciliation_result",
    "PY-04": "validation_result",
    "PY-05": "qpa_validation_result",
    "PY-06": "payment_validation_result",
    "PY-07": "eligibility_pathway_result",
    "PY-08": "deadline_compliance_result",
    "PY-09": "evidence_readiness_result",
    "PY-10": "communication_quality_result",
    "PY-11": "batching_result",
    "PY-12": "financial_exposure_result",
    "PY-13": "dispute_triage_result",
    "PY-14": "similar_dispute_result",
    "PY-15": "negotiation_strategy_result",
    "PY-16": "idr_readiness_result",
}


def derive_business_status(state: Mapping[str, Any]) -> str:
    agent_status = state.get("agent_status", {})
    if not isinstance(agent_status, Mapping):
        return "INCOMPLETE"
    if any(agent_status.get(agent) == "FAILED" for agent in _AGENT_OUTPUTS):
        return "FAILED"
    if any(agent_status.get(agent) != "COMPLETED" for agent in _AGENT_OUTPUTS):
        return "INCOMPLETE"
    if any(
        not isinstance(state.get(output_key), Mapping)
        for output_key in _AGENT_OUTPUTS.values()
    ):
        return "INCOMPLETE"

    outcomes: list[str] = []
    duplicate_status = state.get("duplicate_check_status")
    if duplicate_status == "DUPLICATE":
        return "FAILED"
    if duplicate_status == "INDETERMINATE" or state.get(
        "duplicate_check_review_required"
    ):
        outcomes.append("REVIEW_REQUIRED")

    document = state["document_result"]
    if document.get("review_required") or document.get("status") != "FIELDS_EXTRACTED":
        outcomes.append("REVIEW_REQUIRED")

    reconciliation = state["reconciliation_result"]
    reconciliation_status = reconciliation.get("status")
    if reconciliation_status == "INVALID_DATA":
        return "FAILED"
    if reconciliation_status == "INSUFFICIENT_DATA":
        outcomes.append("INCOMPLETE")
    elif (
        reconciliation_status != "RECONCILED"
        or reconciliation.get("review_required") is True
    ):
        outcomes.append("REVIEW_REQUIRED")

    validation = state["validation_result"]
    validation_status = validation.get("status")
    if validation_status == "INVALID":
        return "FAILED"
    if validation_status == "INCOMPLETE":
        outcomes.append("INCOMPLETE")
    elif validation_status != "VALID" or validation.get("review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    qpa = state["qpa_validation_result"]
    qpa_status = qpa.get("status")
    if qpa_status != "VALIDATED" or qpa.get("review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    payment = state["payment_validation_result"]
    payment_status = payment.get("status")
    if payment_status in ("FAILED", "INVALID"):
        return "FAILED"
    if payment_status == "INCOMPLETE":
        outcomes.append("INCOMPLETE")
    elif payment_status != "PASSED" or payment.get("review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    eligibility = state["eligibility_pathway_result"]
    if eligibility.get("status") != "ELIGIBLE" or eligibility.get("review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    deadline_compliance = state["deadline_compliance_result"]
    if deadline_compliance.get("status") != "COMPLETED" or deadline_compliance.get("review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    evidence = state["evidence_readiness_result"]
    evidence_status = evidence.get("readiness_status")
    if evidence_status in ("NOT_ASSESSED", "INCOMPLETE"):
        outcomes.append("INCOMPLETE")
    elif (
        evidence_status != "READY"
        or evidence.get("review_required") is True
    ):
        outcomes.append("REVIEW_REQUIRED")

    communication = state["communication_quality_result"]
    if (
        communication.get("communication_status") != "NO_DRAFT"
        or communication.get("human_review_required") is True
    ):
        outcomes.append("REVIEW_REQUIRED")

    batching = state["batching_result"]
    if batching.get("overall_status") != "PASS" or batching.get("human_review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    financial = state["financial_exposure_result"]
    if financial.get("status") != "PASS" or financial.get("human_review_required") is True:
        outcomes.append("REVIEW_REQUIRED")

    triage = state["dispute_triage_result"]
    if (
        triage.get("priority_status") != "CONFIGURED"
        or triage.get("escalation_required") is True
        or triage.get("human_review_required") is True
    ):
        outcomes.append("REVIEW_REQUIRED")

    neg_strategy = state["negotiation_strategy_result"]
    if (
        neg_strategy.get("recommendation_status") != "RECOMMENDED"
        or neg_strategy.get("escalation_required") is True
        or neg_strategy.get("human_review_required") is True
    ):
        outcomes.append("REVIEW_REQUIRED")

    idr_readiness = state["idr_readiness_result"]
    if (
        idr_readiness.get("overall_status") != "READY_FOR_NEXT_STAGE"
        or bool(idr_readiness.get("human_review_requirements"))
        or idr_readiness.get("human_review_required") is True
    ):
        outcomes.append("REVIEW_REQUIRED")

    for output_key in (
        "document_result",
        "reconciliation_result",
        "evidence_readiness_result",
        "communication_quality_result",
        "similar_dispute_result",
    ):
        agent_output = state.get(output_key)
        if not isinstance(agent_output, Mapping):
            continue
        ai_enrichment = agent_output.get("ai_enrichment")
        if (
            isinstance(ai_enrichment, Mapping)
            and ai_enrichment.get("available") is False
            and ai_enrichment.get("material_review_required") is True
        ):
            outcomes.append("REVIEW_REQUIRED")

    for outcome in ("INCOMPLETE", "REVIEW_REQUIRED"):
        if outcome in outcomes:
            return outcome
    return "PASSED"
