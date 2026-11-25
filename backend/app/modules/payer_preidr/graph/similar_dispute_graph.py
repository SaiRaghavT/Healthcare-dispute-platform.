from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.similar_dispute_service import (
    find_similar_disputes,
)


class SimilarDisputeState(TypedDict, total=False):
    dispute: dict[str, Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    evidence_readiness_result: dict[str, Any]
    communication_quality_result: dict[str, Any]
    historical_disputes: list[dict[str, Any]]
    historical_embeddings: dict[str, dict[str, Any]]
    organization_id: str | None
    result_limit: int
    similar_dispute_result: dict[str, Any]


def compare_disputes(state: SimilarDisputeState) -> dict[str, Any]:
    result = find_similar_disputes(state)
    return {"similar_dispute_result": result.model_dump(mode="python")}


def build_similar_dispute_graph():
    graph = StateGraph(SimilarDisputeState)
    graph.add_node("compare_disputes", compare_disputes)
    graph.add_edge(START, "compare_disputes")
    graph.add_edge("compare_disputes", END)
    return graph.compile()


similar_dispute_graph = build_similar_dispute_graph()
