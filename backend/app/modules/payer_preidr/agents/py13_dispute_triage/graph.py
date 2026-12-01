"""LangGraph wrapper with schema validation and safe unknown fallbacks."""
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID
from pydantic import BaseModel, TypeAdapter, ValidationError

from .rules import default_config
from .schemas import MAX_REQUEST_BYTES, PY13Config, TriageAssessmentRequest, TriageAssessmentResponse, revalidate
from .service import assess_triage


class PY13State(TypedDict, total=False):
    payload: TriageAssessmentRequest | dict[str, Any]
    config: PY13Config | dict[str, Any] | None
    request: TriageAssessmentRequest
    validated_config: PY13Config
    response: dict[str, Any]
    validation_errors: list[str]


def _fallback(state, errors, internal=False):
    # Extract only metadata: invalid nested evidence must not erase valid identity.
    value = state.get('request', state.get('payload'))
    raw = value.__dict__ if isinstance(value, BaseModel) else value if isinstance(value, dict) else {}
    unavailable = []

    def retained(name, validator, sentinel):
        try:
            return validator(raw.get(name))
        except (ValueError, TypeError, ArithmeticError):
            unavailable.append(name)
            return sentinel

    def identifier(value):
        if not isinstance(value, str) or len(value) > MAX_REQUEST_BYTES or not value.strip():
            raise ValueError('invalid identity')
        return value.strip()

    def parsed_timestamp(value):
        if not isinstance(value, (datetime, str)) or isinstance(value, str) and len(value) > MAX_REQUEST_BYTES:
            raise ValueError('timestamp unavailable')
        parsed = TypeAdapter(datetime).validate_python(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError('timestamp timezone unavailable')
        return parsed

    dispute_id = retained('dispute_id', identifier, 'unknown')
    assessment_id = retained('assessment_id', TypeAdapter(UUID).validate_python, UUID(int=0))
    correlation_id = retained('correlation_id', identifier, 'unknown')
    timestamp = retained('assessment_timestamp', parsed_timestamp, datetime(1970, 1, 1, tzinfo=timezone.utc))
    warnings = ["PY-13 could not complete triage; human review is required."]
    if unavailable:
        warnings.append('Missing/invalid metadata uses explicit sentinel values, not authoritative identities or timestamps.')
    response = TriageAssessmentResponse(dispute_id=dispute_id, assessment_id=assessment_id,
        correlation_id=correlation_id, assessment_timestamp=timestamp, priority=None,
        priority_status="UNKNOWN", overall_score=None, dimensions=[], escalation_required=False,
        escalation_reasons=[], human_review_required=True,
        human_review_reasons=["assessment_execution_failed" if internal else "validation_error"],
        recommended_actions=[], selected_rule_id=None, selected_rule_version=None,
        ruleset_version=default_config().ruleset_version, software_version=default_config().software_version,
        missing_information=unavailable, warnings=warnings,
        validation_errors=errors)
    return response.model_dump(mode="json")


def build_py13_graph():
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(PY13State)

    def validate(state):
        try:
            request = revalidate(TriageAssessmentRequest, state.get("payload"))
            raw_config = state.get("config")
            config = default_config() if raw_config is None else revalidate(PY13Config, raw_config)
            return {"request": request, "validated_config": config}
        except ValidationError as exc:
            errors = [".".join(str(part) for part in error["loc"]) for error in exc.errors()]
            return {"response": _fallback(state, errors)}
        except (ValueError, TypeError, ArithmeticError, RecursionError):
            return {"response": _fallback(state, ['invalid_or_oversized_input'])}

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
