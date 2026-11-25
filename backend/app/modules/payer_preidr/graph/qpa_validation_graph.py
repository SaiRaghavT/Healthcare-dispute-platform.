"""LangGraph workflow for PY-05 QPA Validation."""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.qpa_validation_service import (
    validate_qpa,
)


class QPAValidationState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    document_results: list[Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    qpa_input: dict[str, Any]
    qpa_rules: dict[str, Any]
    qpa_validation_result: dict[str, Any]
    error: str


def validate_input_node(state: QPAValidationState) -> dict[str, str]:
    if not isinstance(state.get("dispute"), dict):
        return {"error": "A valid dispute dictionary is required."}
    for optional_dict in (
        "document_result",
        "reconciliation_result",
        "validation_result",
        "payment_validation_result",
        "qpa_input",
        "qpa_rules",
    ):
        value = state.get(optional_dict)
        if value is not None and not isinstance(value, dict):
            return {"error": f"{optional_dict} must be a dictionary when provided."}
    return {}


def run_qpa_validation_node(state: QPAValidationState) -> dict[str, Any]:
    payload = {
        key: state[key]
        for key in (
            "dispute",
            "document_result",
            "document_results",
            "reconciliation_result",
            "validation_result",
            "payment_validation_result",
            "qpa_input",
            "qpa_rules",
        )
        if key in state and state[key] is not None
    }
    try:
        result = validate_qpa(payload)
    except (TypeError, ValueError):
        return {"error": "QPA validation could not be completed."}
    return {"qpa_validation_result": result}


def _route(state: QPAValidationState) -> str:
    return "end" if state.get("error") else "validate_qpa"


def build_qpa_validation_graph():
    graph = StateGraph(QPAValidationState)
    graph.add_node("validate_input", validate_input_node)
    graph.add_node("validate_qpa", run_qpa_validation_node)
    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges(
        "validate_input",
        _route,
        {"validate_qpa": "validate_qpa", "end": END},
    )
    graph.add_edge("validate_qpa", END)
    return graph.compile()


qpa_validation_graph = build_qpa_validation_graph()
