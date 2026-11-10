"""Small side-effect-free LangGraph workflow for PY-08."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID, uuid4

from pydantic import ValidationError

from .rules import default_config, executable_rules, is_executable
from .schemas import (
    AssessmentStatus,
    DeadlineAssessmentRequest,
    DeadlineAssessmentResponse,
    DeadlineResult,
    DeadlineRule,
    DeadlineRuleConfig,
    DeadlineStatus,
)
from .service import _evaluate_rule, aggregate_results


class PY08State(TypedDict, total=False):
    payload: DeadlineAssessmentRequest | dict[str, Any]
    config: DeadlineRuleConfig | dict[str, Any] | None
    request: DeadlineAssessmentRequest
    validated_config: DeadlineRuleConfig
    selected_rules: list[DeadlineRule]
    ignored_rules: list[DeadlineRule]
    deadline_results: list[DeadlineResult]
    response: dict[str, Any]
    validation_errors: list[str]
    fatal_error: bool


def _fallback(state: PY08State, errors: list[str], internal: bool = False) -> dict[str, Any]:
    payload = state.get("payload")
    if isinstance(payload, DeadlineAssessmentRequest):
        dispute_id = payload.dispute_id
        assessment_id = payload.assessment_id
        correlation_id = payload.correlation_id
        assessment_timestamp = payload.assessment_timestamp
    else:
        raw = payload if isinstance(payload, dict) else {}
        dispute_id = raw.get("dispute_id")
        if not isinstance(dispute_id, str) or not dispute_id.strip():
            dispute_id = "unknown"
        try:
            assessment_id = UUID(str(raw["assessment_id"])) if raw.get("assessment_id") else uuid4()
        except (ValueError, TypeError):
            assessment_id = uuid4()
        correlation_id = raw.get("correlation_id")
        if not isinstance(correlation_id, str) or not correlation_id.strip():
            correlation_id = "unknown"
        assessment_timestamp = datetime.now(timezone.utc)
    code = "execution_error" if internal else "validation_error"
    message = (
        "PY-08 could not complete the assessment; human review is required."
        if internal else "PY-08 request or rule configuration failed schema validation."
    )
    return DeadlineAssessmentResponse(
        dispute_id=dispute_id,
        assessment_id=assessment_id,
        correlation_id=correlation_id,
        overall_assessment_status=AssessmentStatus.UNKNOWN,
        deadline_results=[DeadlineResult(
            status=DeadlineStatus.UNKNOWN,
            calculation_explanation=message,
            human_review_required=True,
            review_reason_codes=[code],
        )],
        missing_event_information=[], conflicting_event_information=[], invalid_event_information=[],
        compliance_risk_flags=["deadline_assessment_unknown"], evidence_references=[], source_references=[],
        human_review_required=True, review_reason_codes=[code], assessment_timestamp=assessment_timestamp,
        ruleset_version=default_config().ruleset_version,
        software_version=default_config().software_version,
        validation_errors=errors,
    ).model_dump(mode="json")


def _validate_request(state: PY08State) -> PY08State:
    try:
        request = DeadlineAssessmentRequest.model_validate(state.get("payload"))
        raw_config = state.get("config")
        config = default_config() if raw_config is None else DeadlineRuleConfig.model_validate(raw_config)
        return {"request": request, "validated_config": config}
    except ValidationError as exc:
        locations = [".".join(str(part) for part in item["loc"]) for item in exc.errors()]
        return {"validation_errors": locations}


def _normalize_events(state: PY08State) -> PY08State:
    # Schema validation preserves event dates, timestamps, zones, and provenance as supplied.
    return {}


def _select_approved_rules(state: PY08State) -> PY08State:
    active = executable_rules(state["request"], state["validated_config"])
    ignored = [
        rule for rule in state["validated_config"].rules
        if not is_executable(rule, state["validated_config"].allow_test_fixtures)
    ]
    return {"selected_rules": active, "ignored_rules": ignored}


def _evaluate_deadline_rules(state: PY08State) -> PY08State:
    return {
        "deadline_results": [
            _evaluate_rule(state["request"], rule, state["validated_config"])
            for rule in state["selected_rules"]
        ]
    }


def _calculate_deadlines(state: PY08State) -> PY08State:
    # Each rule evaluation above performs pure date calculation and adjustment handling.
    return {}


def _assess_compliance(state: PY08State) -> PY08State:
    response = aggregate_results(
        state["request"], state["validated_config"], state.get("selected_rules", []),
        state.get("deadline_results", []), state.get("ignored_rules", []),
    )
    return {"response": response.model_dump(mode="json")}


def _determine_review_requirement(state: PY08State) -> PY08State:
    if state.get("validation_errors"):
        return {"response": _fallback(state, state["validation_errors"])}
    return {}


def _safe(function):
    def wrapped(state: PY08State) -> PY08State:
        if state.get("fatal_error"):
            return {}
        if state.get("validation_errors"):
            if function is _determine_review_requirement:
                return function(state)
            return {}
        try:
            return function(state)
        except Exception:
            return {
                "fatal_error": True,
                "response": _fallback(state, ["assessment_execution_failed"], internal=True),
            }
    return wrapped


def build_py08_graph():
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY08State)
    graph.add_node("validate_request", _safe(_validate_request))
    graph.add_node("normalize_events", _safe(_normalize_events))
    graph.add_node("select_approved_rules", _safe(_select_approved_rules))
    graph.add_node("evaluate_deadline_rules", _safe(_evaluate_deadline_rules))
    graph.add_node("calculate_deadlines", _safe(_calculate_deadlines))
    graph.add_node("assess_compliance", _safe(_assess_compliance))
    graph.add_node("determine_review_requirement", _safe(_determine_review_requirement))
    graph.add_edge(START, "validate_request")
    graph.add_edge("validate_request", "normalize_events")
    graph.add_edge("normalize_events", "select_approved_rules")
    graph.add_edge("select_approved_rules", "evaluate_deadline_rules")
    graph.add_edge("evaluate_deadline_rules", "calculate_deadlines")
    graph.add_edge("calculate_deadlines", "assess_compliance")
    graph.add_edge("assess_compliance", "determine_review_requirement")
    graph.add_edge("determine_review_requirement", END)
    return graph.compile()
