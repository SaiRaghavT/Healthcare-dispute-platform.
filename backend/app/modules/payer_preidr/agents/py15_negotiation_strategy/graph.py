"""Side-effect-free PY-15 LangGraph validation and strategy workflow."""
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID, uuid4

from pydantic import ValidationError

from .rules import default_config
from .schemas import (NegotiationAssessmentRequest, NegotiationAssessmentResponse,
                      InitialOfferRecommendation, NegotiationCommunicationDraft,
                      OfferRange, PY15Config, StrategyClass)
from .service import assess_negotiation


class PY15State(TypedDict, total=False):
    payload: NegotiationAssessmentRequest | dict[str, Any]
    config: PY15Config | dict[str, Any] | None
    request: NegotiationAssessmentRequest
    validated_config: PY15Config
    response: dict[str, Any]


def _fallback(state, errors, internal=False):
    raw = state.get("payload") if isinstance(state.get("payload"), dict) else {}
    try:
        request = NegotiationAssessmentRequest.model_validate(state.get("payload"))
        dispute_id, assessment_id = request.dispute_id, request.assessment_id
        correlation_id, timestamp = request.correlation_id, request.assessment_timestamp
    except Exception:
        dispute_id = raw.get("dispute_id") if isinstance(raw.get("dispute_id"), str) and raw.get("dispute_id").strip() else "unknown"
        try:
            assessment_id = UUID(str(raw.get("assessment_id"))) if raw.get("assessment_id") else uuid4()
        except (ValueError, TypeError):
            assessment_id = uuid4()
        correlation_id = raw.get("correlation_id") if isinstance(raw.get("correlation_id"), str) else "unknown"
        timestamp = datetime.now(timezone.utc)
    response = NegotiationAssessmentResponse(dispute_id=dispute_id, assessment_id=assessment_id,
        correlation_id=correlation_id, assessment_timestamp=timestamp,
        recommendation_status="VALIDATION_ERROR" if not internal else "REVIEW_REQUIRED",
        should_consider_negotiating=None, strategy=StrategyClass.NO_RECOMMENDATION,
        strategy_rule_id=None, strategy_rule_version=None, strategy_rule_source_reference=None,
        rationale=["No negotiation recommendation was made because evaluation did not complete."],
        factors=[], offer_range=OfferRange(status="UNAVAILABLE", missing_information=["assessment_unavailable"],
            explanation="Offer range unavailable because assessment did not complete."),
        initial_offer_recommendation=InitialOfferRecommendation(status="UNAVAILABLE",
            explanation="Offer recommendation unavailable because assessment did not complete."),
        counteroffer_evaluation=None, concession_assessment=None, negotiation_history=[],
        human_approved_offer=None, scenario_comparisons=[],
        communication_draft=NegotiationCommunicationDraft(),
        py05_qpa_context=None, py07_eligibility_context=None, py08_deadline_context=None,
        py11_batching_context=None, financial_context=None, py13_triage_context=None,
        prediction_status="UNAVAILABLE", prediction=None,
        human_review_required=True, human_review_reasons=["assessment_execution_failed" if internal else "validation_error"],
        escalation_required=False, escalation_reasons=[], next_actions=["Route for human review; do not take negotiation or financial action."],
        missing_information=[], warnings=["PY-15 could not complete; no action is authorized."],
        ruleset_version=default_config().ruleset_version, software_version=default_config().software_version,
        validation_errors=errors)
    return response.model_dump(mode="json")


def build_py15_graph():
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(PY15State)

    def validate_request(state):
        try:
            request = NegotiationAssessmentRequest.model_validate(state.get("payload"))
            raw_config = state.get("config")
            config = default_config() if raw_config is None else PY15Config.model_validate(raw_config)
            return {"request": request, "validated_config": config}
        except ValidationError as exc:
            errors = [".".join(str(part) for part in item["loc"]) for item in exc.errors()]
            return {"response": _fallback(state, errors)}

    def evaluate(state):
        if "response" in state:
            return {}
        try:
            response = assess_negotiation(state["request"], state["validated_config"])
            return {"response": response.model_dump(mode="json")}
        except Exception:
            return {"response": _fallback(state, ["assessment_execution_failed"], internal=True)}

    graph.add_node("validate_request_and_configuration", validate_request)
    graph.add_node("evaluate_strategy_offer_and_review", evaluate)
    graph.add_edge(START, "validate_request_and_configuration")
    graph.add_edge("validate_request_and_configuration", "evaluate_strategy_offer_and_review")
    graph.add_edge("evaluate_strategy_offer_and_review", END)
    return graph.compile()
