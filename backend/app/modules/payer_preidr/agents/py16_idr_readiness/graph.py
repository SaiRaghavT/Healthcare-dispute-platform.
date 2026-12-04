"""Side-effect-free LangGraph boundary for PY-16."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID, uuid4

from pydantic import ValidationError

from .rules import default_config
from .schemas import (Dimension, DimensionAssessment, DimensionStatus, PY16Config,
                      PY16Request, PY16Response, ReadinessStatus)
from .service import assess_readiness


logger = logging.getLogger(__name__)


class PY16State(TypedDict, total=False):
    payload: PY16Request | dict[str, Any]
    config: PY16Config | dict[str, Any] | None
    request: PY16Request
    validated_config: PY16Config
    response: dict[str, Any]


def _fallback(state: PY16State, errors: list[str], internal: bool = False) -> dict[str, Any]:
    raw = state.get("payload")
    raw = raw if isinstance(raw, dict) else {}
    try:
        req = PY16Request.model_validate(state.get("payload"))
        dispute_id, assessment_id = req.dispute_id, req.assessment_id
        correlation_id, timestamp = req.correlation_id, req.assessment_timestamp
    except Exception:
        dispute_id = raw.get("dispute_id") if isinstance(raw.get("dispute_id"), str) else "unknown"
        try: assessment_id = UUID(str(raw.get("assessment_id"))) if raw.get("assessment_id") else uuid4()
        except (ValueError, TypeError): assessment_id = uuid4()
        correlation_id = raw.get("correlation_id") if isinstance(raw.get("correlation_id"), str) else "unknown"
        timestamp = datetime.now(timezone.utc)
    cfg = default_config()
    response = PY16Response(dispute_id=dispute_id, assessment_id=assessment_id, correlation_id=correlation_id,
        assessment_timestamp=timestamp, overall_status=ReadinessStatus.UNKNOWN,
        overall_explanation="PY-16 did not complete validation or assessment; no progression is recommended.",
        dimensions=[DimensionAssessment(dimension=d, status=DimensionStatus.UNKNOWN, source_agent="PY-16",
            source_status="ASSESSMENT_UNAVAILABLE", explanation="Assessment unavailable.",
            missing_information=["assessment_unavailable"], human_review_required=True) for d in Dimension],
        upstream_agent_statuses=[], findings=[], blockers=[], missing_requirements=["valid_assessment"],
        conflicts_and_exceptions=[], human_review_requirements=["PY-16 validation or execution failed"],
        pending_approvals=[], recommended_corrective_actions=[], ordered_action_plan=[],
        evidence_completeness_summary="Unavailable; evidence references are not verified.",
        source_agent_references=[], rule_id=None, rule_version=None, rule_approval_status=None,
        audit_inputs={"validation_errors": errors, "internal_error": internal},
        ruleset_version=cfg.ruleset_version, software_version=cfg.software_version,
        validation_errors=errors)
    return response.model_dump(mode="json")


def build_py16_graph():
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(PY16State)

    def validate(state):
        try:
            raw_payload = state.get("payload")
            if isinstance(raw_payload, PY16Request):
                raw_payload = raw_payload.model_dump(mode="python", warnings=False)
            request = PY16Request.model_validate(raw_payload)
            # Reconstruct nested models too: model_copy/model_construct and mutable
            # instances are not validation or trust boundaries.
            request = PY16Request.model_validate(request.model_dump(mode="python"))
            raw_config = state.get("config")
            if isinstance(raw_config, PY16Config):
                raw_config = raw_config.model_dump(mode="python", warnings=False)
            config = default_config() if raw_config is None else PY16Config.model_validate(raw_config)
            config = PY16Config.model_validate(config.model_dump(mode="python"))
            return {"request": request, "validated_config": config}
        except ValidationError as exc:
            return {"response": _fallback(state, [".".join(str(p) for p in e["loc"]) for e in exc.errors()])}
        except (ValueError, TypeError, AttributeError):
            return {"response": _fallback(state, ["request_or_configuration_invalid"])}

    def inspect_and_assess(state):
        if "response" in state:
            return {}
        try:
            result = assess_readiness(state["request"], state["validated_config"])
            return {"response": result.model_dump(mode="json")}
        except Exception:
            logger.exception("PY-16 assessment failed; returning a fail-closed result.")
            return {"response": _fallback(state, ["assessment_execution_failed"], internal=True)}

    graph.add_node("validate_request_and_configuration", validate)
    graph.add_node("inspect_upstream_evidence_and_approvals", inspect_and_assess)
    graph.add_edge(START, "validate_request_and_configuration")
    graph.add_edge("validate_request_and_configuration", "inspect_upstream_evidence_and_approvals")
    graph.add_edge("inspect_upstream_evidence_and_approvals", END)
    return graph.compile()
