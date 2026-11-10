"""Deterministic LangGraph workflow for the PY-07 screening service."""

from __future__ import annotations

from typing import Any, TypedDict
from uuid import UUID, uuid4

from pydantic import ValidationError

from .rules import default_config, select_rules
from .schemas import (
    AssessmentStatus,
    EligibilityAssessmentRequest,
    EligibilityAssessmentResponse,
    EligibilityFinding,
    PY07Config,
    RuleDefinition,
    RuleEvaluationResult,
)
from .service import _evaluate_rule, aggregate_results


class PY07State(TypedDict, total=False):
    payload: EligibilityAssessmentRequest | dict[str, Any]
    config: PY07Config | dict[str, Any] | None
    request: EligibilityAssessmentRequest
    validated_config: PY07Config
    selected_rules: list[RuleDefinition]
    ignored_rules: list[RuleDefinition]
    evaluations: list[RuleEvaluationResult]
    response: dict[str, Any]
    validation_errors: list[str]
    internal_error: bool


def _fallback_response(state: PY07State, errors: list[str], internal: bool = False) -> dict[str, Any]:
    raw = state.get("payload")
    raw = raw if isinstance(raw, dict) else {}
    dispute_id = raw.get("dispute_id")
    if not isinstance(dispute_id, str) or not dispute_id.strip():
        dispute_id = "unknown"
    assessment_id = raw.get("assessment_id")
    try:
        assessment_id = UUID(str(assessment_id)) if assessment_id else uuid4()
    except (ValueError, TypeError):
        assessment_id = uuid4()
    correlation_id = raw.get("correlation_id")
    if not isinstance(correlation_id, str) or not correlation_id.strip():
        correlation_id = "unknown"
    code = "system_error" if internal else "input_invalid"
    explanation = (
        "PY-07 could not complete the assessment; human review is required."
        if internal else "PY-07 request or configuration failed schema validation."
    )
    return EligibilityAssessmentResponse(
        dispute_id=dispute_id,
        assessment_id=assessment_id,
        correlation_id=correlation_id,
        assessment_status=AssessmentStatus.UNKNOWN,
        potential_federal_idr_eligibility=None,
        human_review_required=True,
        findings=[EligibilityFinding(code=code, status=AssessmentStatus.UNKNOWN, explanation=explanation)],
        rule_references=[], evidence_references=[], missing_information=[], conflicting_information=[],
        review_reason_codes=[code], ruleset_version=default_config().ruleset_version,
        validation_errors=errors,
    ).model_dump(mode="json")


def _validate_request(state: PY07State) -> PY07State:
    try:
        request = EligibilityAssessmentRequest.model_validate(state.get("payload"))
        raw_config = state.get("config")
        config = default_config() if raw_config is None else PY07Config.model_validate(raw_config)
        return {"request": request, "validated_config": config}
    except ValidationError as exc:
        errors = [".".join(str(part) for part in item["loc"]) for item in exc.errors()]
        return {"validation_errors": errors}


def _normalize_facts(state: PY07State) -> PY07State:
    # Schemas normalize evidence references and preserve fact availability/provenance.
    return {}


def _select_approved_rules(state: PY07State) -> PY07State:
    active, ignored = select_rules(state["request"], state["validated_config"])
    return {"selected_rules": active, "ignored_rules": ignored}


def _evaluate_rules(state: PY07State) -> PY07State:
    return {
        "evaluations": [
            _evaluate_rule(state["request"], rule) for rule in state["selected_rules"]
        ]
    }


def _detect_conflicts(state: PY07State) -> PY07State:
    # Conflict details stay on each fact/rule and are retained for aggregation.
    return {}


def _aggregate_results(state: PY07State) -> PY07State:
    result = aggregate_results(
        state["request"], state["validated_config"], state.get("evaluations", []),
        state.get("ignored_rules", []),
    )
    return {"response": result.model_dump(mode="json")}


def _determine_human_review(state: PY07State) -> PY07State:
    if state.get("validation_errors"):
        return {"response": _fallback_response(state, state["validation_errors"])}
    return {}


def _safe_node(function):
    def wrapped(state: PY07State) -> PY07State:
        if state.get("validation_errors"):
            if function is _determine_human_review:
                return function(state)
            return {}
        try:
            return function(state)
        except Exception:
            return {
                "internal_error": True,
                "response": _fallback_response(state, ["assessment_execution_failed"], internal=True),
            }
    return wrapped


def build_py07_graph():
    """Compile the graph lazily, matching the repository's PY-05 convention."""
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY07State)
    graph.add_node("validate_request", _safe_node(_validate_request))
    graph.add_node("normalize_facts", _safe_node(_normalize_facts))
    graph.add_node("select_approved_rules", _safe_node(_select_approved_rules))
    graph.add_node("evaluate_rules", _safe_node(_evaluate_rules))
    graph.add_node("detect_conflicts", _safe_node(_detect_conflicts))
    graph.add_node("aggregate_results", _safe_node(_aggregate_results))
    graph.add_node("determine_human_review", _safe_node(_determine_human_review))
    graph.add_edge(START, "validate_request")
    graph.add_edge("validate_request", "normalize_facts")
    graph.add_edge("normalize_facts", "select_approved_rules")
    graph.add_edge("select_approved_rules", "evaluate_rules")
    graph.add_edge("evaluate_rules", "detect_conflicts")
    graph.add_edge("detect_conflicts", "aggregate_results")
    graph.add_edge("aggregate_results", "determine_human_review")
    graph.add_edge("determine_human_review", END)
    return graph.compile()
