from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.communication_quality_service import (
    evaluate_communication_quality,
    load_communication_quality_config,
)


class CommunicationQualityState(TypedDict, total=False):
    dispute: dict[str, Any]
    reconciliation_result: dict[str, Any]
    validation_result: dict[str, Any]
    payment_validation_result: dict[str, Any]
    evidence_readiness_result: dict[str, Any]
    communication_draft: str | None
    generate_communication_draft: bool
    communication_template: str
    required_information: list[str]
    max_sentence_words: int | None
    tone_review_terms: list[str]
    communication_quality_result: dict[str, Any]


def assess_communication(state: CommunicationQualityState) -> dict[str, Any]:
    config = load_communication_quality_config()
    result = evaluate_communication_quality(
        {
            "dispute": state["dispute"],
            "reconciliation_result": state["reconciliation_result"],
            "validation_result": state["validation_result"],
            "payment_validation_result": state["payment_validation_result"],
            "evidence_readiness_result": state["evidence_readiness_result"],
            "communication_draft": state.get("communication_draft"),
            "generate_communication_draft": state.get(
                "generate_communication_draft",
                False,
            ),
            "communication_template": state.get(
                "communication_template",
                "GENERAL_REVIEW",
            ),
            "required_information": state.get(
                "required_information",
                config["required_information"],
            ),
            "max_sentence_words": state.get(
                "max_sentence_words",
                config["max_sentence_words"],
            ),
            "tone_review_terms": state.get(
                "tone_review_terms",
                config["tone_review_terms"],
            ),
        }
    )
    return {"communication_quality_result": result.model_dump(mode="python")}


def build_communication_quality_graph():
    graph = StateGraph(CommunicationQualityState)
    graph.add_node("assess_communication", assess_communication)
    graph.add_edge(START, "assess_communication")
    graph.add_edge("assess_communication", END)
    return graph.compile()


communication_quality_graph = build_communication_quality_graph()
