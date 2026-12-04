"""LangGraph workflow for PY-08 Deadline & Compliance."""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.deadline_compliance_service import (
    evaluate_deadline_compliance,
)


class DeadlineComplianceState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    document_results: list[Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    qpa_validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    eligibility_pathway_result: dict[str, Any]
    deadline_input: dict[str, Any]
    deadline_rules: dict[str, Any]
    crm_events: list[dict[str, Any]]
    deadline_compliance_result: dict[str, Any]
    error: str


def validate_input_node(state: DeadlineComplianceState) -> dict[str, str]:
    if not isinstance(state.get("dispute"), dict):
        return {"error": "A valid dispute dictionary is required."}
    for optional_dict in (
        "document_result",
        "reconciliation_result",
        "validation_result",
        "qpa_validation_result",
        "payment_validation_result",
        "eligibility_pathway_result",
        "deadline_input",
        "deadline_rules",
    ):
        value = state.get(optional_dict)
        if value is not None and not isinstance(value, dict):
            return {"error": f"{optional_dict} must be a dictionary when provided."}
    crm_events = state.get("crm_events")
    if crm_events is not None and not isinstance(crm_events, list):
        return {"error": "crm_events must be a list when provided."}
    return {}


def evaluate_deadlines_node(state: DeadlineComplianceState) -> dict[str, Any]:
    payload = {
        key: state[key]
        for key in (
            "dispute",
            "document_result",
            "document_results",
            "reconciliation_result",
            "validation_result",
            "qpa_validation_result",
            "payment_validation_result",
            "eligibility_pathway_result",
            "deadline_input",
            "deadline_rules",
            "crm_events",
        )
        if key in state and state[key] is not None
    }
    try:
        result = evaluate_deadline_compliance(payload)
    except (TypeError, ValueError):
        return {"error": "Deadline and compliance evaluation could not be completed."}
    return {
        "deadline_compliance_result": (
            result.model_dump(mode="json")
            if hasattr(result, "model_dump")
            else result
        )
    }


def _route(state: DeadlineComplianceState) -> str:
    return "end" if state.get("error") else "evaluate_deadlines"


def build_deadline_compliance_graph():
    graph = StateGraph(DeadlineComplianceState)
    graph.add_node("validate_input", validate_input_node)
    graph.add_node("evaluate_deadlines", evaluate_deadlines_node)
    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges(
        "validate_input",
        _route,
        {"evaluate_deadlines": "evaluate_deadlines", "end": END},
    )
    graph.add_edge("evaluate_deadlines", END)
    return graph.compile()


deadline_compliance_graph = build_deadline_compliance_graph()
