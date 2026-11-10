"""Independently callable PY-11 public entry point."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .graph import build_py11_graph
from .schemas import BatchAssessmentRequest, BatchAssessmentResponse, BatchingConfig


def run_py11(
    payload: BatchAssessmentRequest | dict[str, Any],
    config: BatchingConfig | dict[str, Any] | None = None,
) -> BatchAssessmentResponse:
    """Evaluate configured grouping compatibility and return an auditable proposal."""
    try:
        result = build_py11_graph().invoke({"payload": payload, "config": config})
        return BatchAssessmentResponse.model_validate(result["response"])
    except ValidationError:
        raw = payload if isinstance(payload, dict) else {}
        dispute_id = payload.dispute_id if isinstance(payload, BatchAssessmentRequest) else raw.get("dispute_id")
        assessment_id = payload.assessment_id if isinstance(payload, BatchAssessmentRequest) else raw.get("assessment_id")
        correlation_id = payload.correlation_id if isinstance(payload, BatchAssessmentRequest) else raw.get("correlation_id")
        return _error_response(dispute_id, assessment_id, correlation_id, "response_validation_error")
    except Exception:
        raw = payload if isinstance(payload, dict) else {}
        return _error_response(raw.get("dispute_id"), raw.get("assessment_id"), raw.get("correlation_id"),
                               "assessment_execution_failed")


def _error_response(dispute_id, assessment_id, correlation_id, code: str) -> BatchAssessmentResponse:
    from datetime import datetime, timezone
    from uuid import UUID, uuid4

    from .rules import default_config
    from .schemas import AssessmentStatus, FindingStatus, UnassignedLineItem

    try:
        parsed_id = UUID(str(assessment_id)) if assessment_id else uuid4()
    except (ValueError, TypeError):
        parsed_id = uuid4()
    message = "PY-11 could not complete the assessment; human review is required."
    return BatchAssessmentResponse(
        dispute_id=dispute_id if isinstance(dispute_id, str) and dispute_id.strip() else "unknown",
        assessment_id=parsed_id,
        correlation_id=correlation_id if isinstance(correlation_id, str) and correlation_id.strip() else "unknown",
        overall_status=AssessmentStatus.UNKNOWN,
        proposed_groups=[], unassigned_line_items=[], duplicate_findings=[],
        conflict_findings=[], incompatibility_findings=[], missing_information=[], applied_rules=[],
        human_review_required=True, human_review_reasons=[code], warnings=[message],
        ruleset_version=default_config().ruleset_version,
        software_version=default_config().software_version,
        assessment_timestamp=datetime.now(timezone.utc),
        validation_errors=[code],
    )
