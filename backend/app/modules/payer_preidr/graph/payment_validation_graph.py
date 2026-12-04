from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.agents.payment_validation_agent import (
    payment_validation_agent,
)


class PaymentValidationState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_rules: dict[str, Any]
    payment_validation_result: dict[str, Any]
    error: str


def validate_input_node(state: PaymentValidationState) -> dict[str, str]:
    for field_name in (
        "dispute",
        "document_result",
        "reconciliation_result",
        "validation_result",
    ):
        if not isinstance(state.get(field_name), dict):
            return {"error": f"A valid {field_name} dictionary is required."}
    extracted = state["document_result"].get("extracted_fields", {})
    if not isinstance(extracted, dict):
        return {"error": "Document result must contain an extracted_fields dictionary."}
    return {}


def validate_payment_node(
    state: PaymentValidationState,
) -> dict[str, Any]:
    try:
        result = payment_validation_agent.validate(
            dispute=state["dispute"],
            document_result=state["document_result"],
            reconciliation_result=state["reconciliation_result"],
            validation_result=state["validation_result"],
            config=state.get("payment_rules"),
        )
    except (TypeError, ValueError):
        return {"error": "Payment validation could not be completed."}
    return {"payment_validation_result": result}


def route_after_input_validation(state: PaymentValidationState) -> str:
    return "end" if state.get("error") else "validate_payment"


def build_payment_validation_graph():
    graph = StateGraph(PaymentValidationState)
    graph.add_node("validate_input", validate_input_node)
    graph.add_node("validate_payment", validate_payment_node)
    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges(
        "validate_input",
        route_after_input_validation,
        {"validate_payment": "validate_payment", "end": END},
    )
    graph.add_edge("validate_payment", END)
    return graph.compile()


payment_validation_graph = build_payment_validation_graph()
