"""LangGraph workflow for PY-07 Eligibility & Pathway."""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.eligibility_pathway_service import (
    evaluate_eligibility_pathway,
)


class EligibilityPathwayState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    document_results: list[Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    qpa_validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    eligibility_input: dict[str, Any]
    eligibility_rules: dict[str, Any]
    eligibility_pathway_result: dict[str, Any]
    error: str


def validate_input_node(state: EligibilityPathwayState) -> dict[str, str]:
    if not isinstance(state.get("dispute"), dict):
        return {"error": "A valid dispute dictionary is required."}
    for optional_dict in (
        "document_result",
        "reconciliation_result",
        "validation_result",
        "qpa_validation_result",
        "payment_validation_result",
        "eligibility_input",
        "eligibility_rules",
    ):
        value = state.get(optional_dict)
        if value is not None and not isinstance(value, dict):
            return {"error": f"{optional_dict} must be a dictionary when provided."}
    return {}


def evaluate_eligibility_node(state: EligibilityPathwayState) -> dict[str, Any]:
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
            "eligibility_input",
            "eligibility_rules",
        )
        if key in state and state[key] is not None
    }
    try:
        result = evaluate_eligibility_pathway(payload)
    except (TypeError, ValueError):
        return {"error": "Eligibility and pathway evaluation could not be completed."}
    return {
        "eligibility_pathway_result": (
            result.model_dump(mode="json")
            if hasattr(result, "model_dump")
            else result
        )
    }


def _route(state: EligibilityPathwayState) -> str:
    return "end" if state.get("error") else "evaluate_eligibility"


def build_eligibility_pathway_graph():
    graph = StateGraph(EligibilityPathwayState)
    graph.add_node("validate_input", validate_input_node)
    graph.add_node("evaluate_eligibility", evaluate_eligibility_node)
    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges(
        "validate_input",
        _route,
        {"evaluate_eligibility": "evaluate_eligibility", "end": END},
    )
    graph.add_edge("evaluate_eligibility", END)
    return graph.compile()


eligibility_pathway_graph = build_eligibility_pathway_graph()
