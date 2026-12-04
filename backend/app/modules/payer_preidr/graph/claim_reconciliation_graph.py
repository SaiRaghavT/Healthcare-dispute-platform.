from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.claim_reconciliation_service import (
    reconcile_claim,
)


class ClaimReconciliationState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: dict[str, Any]
    document_results: list[dict[str, Any]]
    reconciliation_result: dict[str, Any]
    error: str


def validate_input_node(
    state: ClaimReconciliationState,
) -> dict[str, Any]:

    dispute = state.get("dispute")
    document_result = state.get("document_result")

    if not isinstance(dispute, dict):
        return {"error": "A valid dispute dictionary is required."}

    if not isinstance(document_result, dict):
        return {"error": "A valid document result dictionary is required."}

    if not isinstance(document_result.get("extracted_fields"), dict):
        return {
            "error": "Document result must contain extracted_fields."
        }

    return {}


def reconcile_claim_node(
    state: ClaimReconciliationState,
) -> dict[str, Any]:

    result = reconcile_claim(
        dispute=state["dispute"],
        document_result=state["document_result"],
        document_results=state.get("document_results"),
    )

    return {"reconciliation_result": result}


def route_after_validation(
    state: ClaimReconciliationState,
) -> str:

    if state.get("error"):
        return "end"

    return "reconcile"


def build_claim_reconciliation_graph():
    workflow = StateGraph(ClaimReconciliationState)

    workflow.add_node("validate_input", validate_input_node)
    workflow.add_node("reconcile", reconcile_claim_node)

    workflow.add_edge(START, "validate_input")

    workflow.add_conditional_edges(
        "validate_input",
        route_after_validation,
        {
            "reconcile": "reconcile",
            "end": END,
        },
    )

    workflow.add_edge("reconcile", END)

    return workflow.compile()


claim_reconciliation_graph = build_claim_reconciliation_graph()