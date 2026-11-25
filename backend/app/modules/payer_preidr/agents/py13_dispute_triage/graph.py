"""LangGraph wrapper with schema validation and safe unknown fallbacks."""
from datetime import datetime, timezone
from typing import Any, TypedDict
from pydantic import ValidationError

from .rules import default_config
from .schemas import PY13Config, TriageAssessmentRequest, TriageAssessmentResponse
from .service import assess_triage


class PY13State(TypedDict, total=False):
    payload: TriageAssessmentRequest | dict[str, Any]
    config: PY13Config | dict[str, Any] | None
    request: TriageAssessmentRequest
    validated_config: PY13Config
    response: dict[str, Any]
    validation_errors: list[str]


def _fallback(state, errors, internal=False):
    raw = state.get("payload") if isinstance(state.get("payload"), dict) else {}
    try:
        request = TriageAssessmentRequest.model_validate(state.get("payload"))
        dispute_id, assessment_id = request.dispute_id, request.assessment_id
        correlation_id, timestamp = request.correlation_id, request.assessment_timestamp
    except Exception:
        dispute_id = raw.get("dispute_id") if isinstance(raw.get("dispute_id"), str) and raw.get("dispute_id").strip() else "unknown"
        assessment_id, correlation_id, timestamp = "00000000-0000-0000-0000-000000000000", "unknown", datetime.now(timezone.utc)
    response = TriageAssessmentResponse(dispute_id=dispute_id, assessment_id=assessment_id,
        correlation_id=correlation_id, assessment_timestamp=timestamp, priority=None,
        priority_status="UNKNOWN", overall_score=None, dimensions=[], escalation_required=False,
        escalation_reasons=[], human_review_required=True,
        human_review_reasons=["assessment_execution_failed" if internal else "validation_error"],
        recommended_actions=[], selected_rule_id=None, selected_rule_version=None,
        ruleset_version=default_config().ruleset_version, software_version=default_config().software_version,
        missing_information=[], warnings=["PY-13 could not complete triage; human review is required."],
        validation_errors=errors)
    return response.model_dump(mode="json")


def build_py13_graph():
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(PY13State)

    def validate(state):
        try:
            request = TriageAssessmentRequest.model_validate(state.get("payload"))
            raw_config = state.get("config")
            config = default_config() if raw_config is None else PY13Config.model_validate(raw_config)
            return {"request": request, "validated_config": config}
        except ValidationError as exc:
            errors = [".".join(str(part) for part in error["loc"]) for error in exc.errors()]
            return {"response": _fallback(state, errors)}

    def prioritize(state):
        if "response" in state:
            return {}
        try:
            result = assess_triage(state["request"], state["validated_config"])
            return {"response": result.model_dump(mode="json")}
        except Exception:
            return {"response": _fallback(state, ["assessment_execution_failed"], internal=True)}

    graph.add_node("validate_request_and_policy", validate)
    graph.add_node("evaluate_dimensions_priority_and_actions", prioritize)
    graph.add_edge(START, "validate_request_and_policy")
    graph.add_edge("validate_request_and_policy", "evaluate_dimensions_priority_and_actions")
    graph.add_edge("evaluate_dimensions_priority_and_actions", END)
    return graph.compile()
