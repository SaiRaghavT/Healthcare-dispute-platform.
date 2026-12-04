import os
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.evidence_readiness_service import (
    DEMO_EVIDENCE_RULES,
    evidence_rule_source,
    evaluate_evidence_readiness,
    load_evidence_rules,
)


class EvidenceReadinessState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    document_results: list[Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    evidence_rules: dict[str, list[str]]
    evidence_rule_source: str
    evidence_readiness_result: dict[str, Any]


def assess_evidence(state: EvidenceReadinessState) -> dict[str, Any]:
    if "evidence_rules" in state:
        evidence_rules = state["evidence_rules"]
        rule_source = evidence_rule_source(
            evidence_rules,
            state.get("evidence_rule_source"),
        )
    else:
        evidence_rules = load_evidence_rules()
        rule_source = (
            "CONFIGURED"
            if "PREIDR_EVIDENCE_RULES_JSON" in os.environ
            else "SYNTHETIC_DEMO"
            if evidence_rules == DEMO_EVIDENCE_RULES
            else "NOT_CONFIGURED"
        )
    payload = {
        "dispute": state["dispute"],
        "document_result": state["document_result"],
        "reconciliation_result": state["reconciliation_result"],
        "validation_result": state["validation_result"],
        "payment_validation_result": state["payment_validation_result"],
        "evidence_rules": evidence_rules,
        "evidence_rule_source": rule_source,
    }
    if "document_results" in state:
        payload["document_results"] = state["document_results"]
    result = evaluate_evidence_readiness(payload)
    return {"evidence_readiness_result": result.model_dump(mode="python")}


def build_evidence_readiness_graph():
    graph = StateGraph(EvidenceReadinessState)
    graph.add_node("assess_evidence", assess_evidence)
    graph.add_edge(START, "assess_evidence")
    graph.add_edge("assess_evidence", END)
    return graph.compile()


evidence_readiness_graph = build_evidence_readiness_graph()
