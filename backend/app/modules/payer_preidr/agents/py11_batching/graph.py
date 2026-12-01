"""Side-effect-free LangGraph wrapper around PY-11's deterministic service pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID, uuid4

from pydantic import ValidationError

from .rules import default_config
from .schemas import (
    AssessmentStatus,
    BatchAssessmentRequest,
    BatchAssessmentResponse,
    BatchingConfig,
    UnassignedLineItem,
    FindingStatus,
    LineItem, MAX_REQUEST_LINE_ITEMS, validate_identifier, revalidate,
)
from .service import assess_batching


class PY11State(TypedDict, total=False):
    payload: BatchAssessmentRequest | dict[str, Any]
    config: BatchingConfig | dict[str, Any] | None
    request: BatchAssessmentRequest
    validated_config: BatchingConfig
    assessment: BatchAssessmentResponse
    response: dict[str, Any]
    validation_errors: list[str]
    fatal_error: bool


def _fallback(state: PY11State, errors: list[str], internal: bool = False, code=None) -> dict[str, Any]:
    payload = state.get('request') or state.get('payload')
    def supplied(name, default=None):
        return payload.get(name, default) if isinstance(payload, dict) else getattr(payload, name, default) if isinstance(payload, BatchAssessmentRequest) else default
    def identifier(value):
        try:
            return validate_identifier(value)
        except ValueError:
            return 'unknown'
    dispute_id = identifier(supplied('dispute_id'))
    correlation_id = identifier(supplied('correlation_id'))
    try:
        assessment_id = UUID(str(supplied('assessment_id'))) if supplied('assessment_id') else uuid4()
    except (ValueError, TypeError, AttributeError):
        assessment_id = uuid4()
    try:
        raw_timestamp = supplied('assessment_timestamp')
        timestamp = raw_timestamp if isinstance(raw_timestamp, datetime) else datetime.fromisoformat(str(raw_timestamp).replace('Z', '+00:00'))
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError('unaware timestamp')
    except (ValueError, TypeError, OverflowError):
        timestamp = datetime.now(timezone.utc)
    raw_lines = supplied('line_items', [])
    raw_lines = raw_lines if isinstance(raw_lines, (list, tuple)) else []
    line_ids = []
    for item in raw_lines[:MAX_REQUEST_LINE_ITEMS]:
        candidate = item.get('line_item_id') if isinstance(item, dict) else item.line_item_id if isinstance(item, LineItem) else None
        try:
            line_ids.append(validate_identifier(candidate))
        except ValueError:
            continue
    code = code or ('execution_error' if internal else 'validation_error')
    message = (
        "PY-11 could not complete the assessment; human review is required."
        if internal else "PY-11 request or rule configuration failed schema validation."
    )
    return BatchAssessmentResponse(
        dispute_id=dispute_id if isinstance(dispute_id, str) and dispute_id.strip() else "unknown",
        assessment_id=assessment_id,
        correlation_id=correlation_id if isinstance(correlation_id, str) and correlation_id.strip() else "unknown",
        overall_status=AssessmentStatus.UNKNOWN,
        proposed_groups=[],
        unassigned_line_items=[UnassignedLineItem(
            line_item_id=line_id,
            status=FindingStatus.UNKNOWN,
            reason_code=code,
            explanation=message,
        ) for line_id in dict.fromkeys(line_ids)],
        duplicate_findings=[], conflict_findings=[], incompatibility_findings=[],
        missing_information=[], applied_rules=[], human_review_required=True,
        human_review_reasons=[code],
        warnings=['line_reference_limit_exceeded'] if len(raw_lines) > MAX_REQUEST_LINE_ITEMS else [],
        ruleset_version=(state.get('validated_config') or default_config()).ruleset_version,
        software_version=(state.get('validated_config') or default_config()).software_version,
        assessment_timestamp=timestamp,
        validation_errors=errors,
    ).model_dump(mode="json")


def _validate_request(state: PY11State) -> PY11State:
    request = None
    try:
        request = revalidate(BatchAssessmentRequest, state.get("payload"))
        raw_config = state.get("config")
        config = default_config() if raw_config is None else revalidate(BatchingConfig, raw_config)
        return {"request": request, "validated_config": config}
    except ValidationError as exc:
        return {"validation_errors": [
            'input_invalid:' + '.'.join(str(part) for part in error['loc']) + ':' + error['type'] for error in exc.errors()
        ], **({'request': request} if request is not None else {})}


def _normalize_line_items(state: PY11State) -> PY11State:
    # The deterministic service sorts by stable line-item ID and preserves all provenance.
    return {}


def _assess_batching(state: PY11State) -> PY11State:
    return {"assessment": assess_batching(state["request"], state["validated_config"])}


def _determine_review_requirement(state: PY11State) -> PY11State:
    if state.get("validation_errors"):
        return {"response": _fallback(state, state["validation_errors"])}
    return {}


def _build_response(state: PY11State) -> PY11State:
    assessment = state.get("assessment")
    if assessment is None:
        return {"response": _fallback(state, ["assessment_result_unavailable"], internal=True)}
    return {"response": assessment.model_dump(mode="json")}


def _safe(function):
    def wrapped(state: PY11State) -> PY11State:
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


def build_py11_graph():
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY11State)
    graph.add_node("validate_request", _safe(_validate_request))
    graph.add_node("normalize_line_items", _safe(_normalize_line_items))
    graph.add_node("assess_compatibility_duplicates_and_groups", _safe(_assess_batching))
    graph.add_node("determine_review_requirement", _safe(_determine_review_requirement))
    graph.add_node("build_response", _safe(_build_response))
    graph.add_edge(START, "validate_request")
    graph.add_edge("validate_request", "normalize_line_items")
    graph.add_edge("normalize_line_items", "assess_compatibility_duplicates_and_groups")
    graph.add_edge("assess_compatibility_duplicates_and_groups", "determine_review_requirement")
    graph.add_edge("determine_review_requirement", "build_response")
    graph.add_edge("build_response", END)
    return graph.compile()
