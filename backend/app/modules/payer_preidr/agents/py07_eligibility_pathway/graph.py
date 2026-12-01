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
from .service import (
    _all_fact_paths, _context_conflict_findings, _context_evidence_references,
    _evaluate_rule, aggregate_results,
)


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


def _fallback_response(
    state: PY07State, errors: list[str], internal: bool = False, code: str | None = None,
) -> dict[str, Any]:
    request = state.get("request")
    raw = request if request is not None else state.get("payload")
    if isinstance(raw, EligibilityAssessmentRequest):
        request = raw
        raw = raw.model_dump(mode="python")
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
    code = code or ("system_error" if internal else "input_invalid")
    explanation = (
        "PY-07 could not complete the assessment; human review is required."
        if internal else "PY-07 request or configuration failed schema validation."
    )
    evaluations = state.get("evaluations", [])
    findings = [EligibilityFinding(
        code=f"rule_{evaluation.status.value.casefold()}",
        status=AssessmentStatus(evaluation.status.value), explanation=evaluation.explanation,
        rule_id=evaluation.rule_id, evidence_references=evaluation.evidence_references,
    ) for evaluation in evaluations]
    references = _context_evidence_references(request) if request is not None else []
    conflicts = []
    if request is not None:
        findings.extend(_context_conflict_findings(request))
        conflicts.extend(item.fact_path for item in request.context.conflicts)
        conflicts.extend(path for path, fact in _all_fact_paths(request.context)
                         if fact.availability.value == "conflict")
    findings.append(EligibilityFinding(code=code, status=AssessmentStatus.UNKNOWN, explanation=explanation))
    config = state.get("validated_config") or default_config()
    return EligibilityAssessmentResponse(
        dispute_id=dispute_id,
        assessment_id=assessment_id,
        correlation_id=correlation_id,
        assessment_status=AssessmentStatus.UNKNOWN,
        potential_federal_idr_eligibility=None,
        human_review_required=True,
        findings=findings, rule_evaluations=evaluations,
        rule_references=list(dict.fromkeys(
            f"{r.rule_id}@{r.rule_version}: {r.source_reference}" for r in evaluations)),
        evidence_references=list(dict.fromkeys(references + [
            ref for result in evaluations for ref in result.evidence_references])),
        missing_information=list(dict.fromkeys(
            path for result in evaluations for path in result.missing_information)),
        conflicting_information=list(dict.fromkeys(conflicts + [
            path for result in evaluations for path in result.conflicting_information])),
        review_reason_codes=[code], ruleset_version=config.ruleset_version,
        validation_errors=errors,
    ).model_dump(mode="json")


def _validate_request(state: PY07State) -> PY07State:
    request = None
    try:
        request = EligibilityAssessmentRequest.model_validate(state.get("payload"))
        raw_config = state.get("config")
        config = default_config() if raw_config is None else PY07Config.model_validate(raw_config)
        return {"request": request, "validated_config": config}
    except ValidationError as exc:
        # Report locations and error types, never submitted values or exception text.
        errors = [f"input_invalid:{'.'.join(str(part) for part in item['loc'])}:"
                  f"{item['type']}: schema validation failed" for item in exc.errors()]
        return {"validation_errors": errors, **({"request": request} if request is not None else {})}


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
        return {"response": _fallback_response(
            state, state["validation_errors"], internal=state.get("internal_error", False))}
    return {}


def _safe_node(function, stage_name: str):
    def wrapped(state: PY07State) -> PY07State:
        # A failure response is terminal. Subsequent nodes cannot replace it with a
        # successful aggregation, nor mistake it for an empty approved ruleset.
        if state.get("validation_errors") or state.get("internal_error"):
            return {}
        try:
            update = function(state)
        except Exception:
            errors = [f"assessment_execution_failed:{stage_name}: "
                      "processing failed; human review is required"]
            return {
                "internal_error": True,
                "validation_errors": errors,
                "response": _fallback_response(state, errors, internal=True),
            }
        if update.get("validation_errors"):
            update["response"] = _fallback_response({**state, **update}, update["validation_errors"])
        return update
    return wrapped


def build_py07_graph():
    """Compile the graph lazily, matching the repository's PY-05 convention."""
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY07State)
    graph.add_node("validate_request", _safe_node(_validate_request, "validate_request"))
    graph.add_node("normalize_facts", _safe_node(_normalize_facts, "normalize_facts"))
    graph.add_node("select_approved_rules", _safe_node(_select_approved_rules, "select_approved_rules"))
    graph.add_node("evaluate_rules", _safe_node(_evaluate_rules, "evaluate_rules"))
    graph.add_node("detect_conflicts", _safe_node(_detect_conflicts, "detect_conflicts"))
    graph.add_node("aggregate_results", _safe_node(_aggregate_results, "aggregate_results"))
    graph.add_node("determine_human_review", _safe_node(_determine_human_review, "determine_human_review"))
    graph.add_edge(START, "validate_request")
    graph.add_edge("validate_request", "normalize_facts")
    graph.add_edge("normalize_facts", "select_approved_rules")
    graph.add_edge("select_approved_rules", "evaluate_rules")
    graph.add_edge("evaluate_rules", "detect_conflicts")
    graph.add_edge("detect_conflicts", "aggregate_results")
    graph.add_edge("aggregate_results", "determine_human_review")
    graph.add_edge("determine_human_review", END)
    return graph.compile()
