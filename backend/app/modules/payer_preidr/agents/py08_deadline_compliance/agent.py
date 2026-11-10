"""Public PY-08 entry point."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .graph import build_py08_graph
from .schemas import DeadlineAssessmentRequest, DeadlineAssessmentResponse, DeadlineRuleConfig


def run_py08(
    payload: DeadlineAssessmentRequest | dict[str, Any],
    config: DeadlineRuleConfig | dict[str, Any] | None = None,
) -> DeadlineAssessmentResponse:
    """Run deadline monitoring and return a structured response, including safe errors."""
    try:
        result = build_py08_graph().invoke({"payload": payload, "config": config})
        return DeadlineAssessmentResponse.model_validate(result["response"])
    except ValidationError:
        raw = payload if isinstance(payload, dict) else {}
        dispute_id = payload.dispute_id if isinstance(payload, DeadlineAssessmentRequest) else raw.get("dispute_id")
        correlation_id = payload.correlation_id if isinstance(payload, DeadlineAssessmentRequest) else raw.get("correlation_id")
        return _safe_error_response(dispute_id, correlation_id, "response_validation_error")
    except Exception:
        raw = payload if isinstance(payload, dict) else {}
        return _safe_error_response(raw.get("dispute_id"), raw.get("correlation_id"), "assessment_execution_failed")


def _safe_error_response(dispute_id, correlation_id, code: str) -> DeadlineAssessmentResponse:
    from datetime import datetime, timezone
    from uuid import UUID

    from .rules import default_config
    from .schemas import AssessmentStatus, DeadlineResult, DeadlineStatus

    return DeadlineAssessmentResponse(
        dispute_id=dispute_id if isinstance(dispute_id, str) and dispute_id.strip() else "unknown",
        assessment_id=UUID("00000000-0000-0000-0000-000000000000"),
        correlation_id=correlation_id if isinstance(correlation_id, str) and correlation_id.strip() else "unknown",
        overall_assessment_status=AssessmentStatus.UNKNOWN,
        deadline_results=[DeadlineResult(
            status=DeadlineStatus.UNKNOWN,
            calculation_explanation="PY-08 could not complete the assessment; human review is required.",
            human_review_required=True,
            review_reason_codes=[code],
        )],
        missing_event_information=[], conflicting_event_information=[], invalid_event_information=[],
        compliance_risk_flags=["deadline_assessment_unknown"], evidence_references=[], source_references=[],
        human_review_required=True, review_reason_codes=[code],
        assessment_timestamp=datetime.now(timezone.utc),
        ruleset_version=default_config().ruleset_version,
        software_version=default_config().software_version,
        validation_errors=[code],
    )
