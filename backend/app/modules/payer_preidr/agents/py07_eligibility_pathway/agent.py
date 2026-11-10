"""Public PY-07 entry point."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .graph import build_py07_graph
from .schemas import EligibilityAssessmentRequest, EligibilityAssessmentResponse, PY07Config


def run_py07(
    payload: EligibilityAssessmentRequest | dict[str, Any],
    config: PY07Config | dict[str, Any] | None = None,
) -> EligibilityAssessmentResponse:
    """Run candidate screening and return a structured response for valid or invalid input."""
    try:
        result = build_py07_graph().invoke({"payload": payload, "config": config})
        return EligibilityAssessmentResponse.model_validate(result["response"])
    except ValidationError:
        # Defensive boundary for a malformed graph response; never expose submitted values.
        raw = payload if isinstance(payload, dict) else {}
        dispute_id = payload.dispute_id if isinstance(payload, EligibilityAssessmentRequest) else raw.get("dispute_id")
        correlation_id = payload.correlation_id if isinstance(payload, EligibilityAssessmentRequest) else raw.get("correlation_id")
        return EligibilityAssessmentResponse(
            dispute_id=dispute_id if isinstance(dispute_id, str) and dispute_id.strip() else "unknown",
            assessment_id=(payload.assessment_id if isinstance(payload, EligibilityAssessmentRequest) else
                           "00000000-0000-0000-0000-000000000000"),
            correlation_id=correlation_id if isinstance(correlation_id, str) and correlation_id.strip() else "unknown",
            assessment_status="UNKNOWN",
            potential_federal_idr_eligibility=None,
            human_review_required=True,
            findings=[],
            rule_references=[],
            missing_information=[],
            conflicting_information=[],
            review_reason_codes=["response_validation_error"],
            ruleset_version="py07-empty-production-v1",
            validation_errors=["response_validation_error"],
        )
    except Exception:
        # Keep internal exception details and stack traces out of the public response.
        raw = payload if isinstance(payload, dict) else {}
        dispute_id = raw.get("dispute_id", "unknown")
        correlation_id = raw.get("correlation_id", "unknown")
        return EligibilityAssessmentResponse(
            dispute_id=dispute_id if isinstance(dispute_id, str) and dispute_id.strip() else "unknown",
            assessment_id="00000000-0000-0000-0000-000000000000",
            correlation_id=correlation_id if isinstance(correlation_id, str) and correlation_id.strip() else "unknown",
            assessment_status="UNKNOWN",
            potential_federal_idr_eligibility=None,
            human_review_required=True,
            findings=[],
            rule_references=[],
            missing_information=[],
            conflicting_information=[],
            review_reason_codes=["assessment_execution_failed"],
            ruleset_version="py07-empty-production-v1",
            validation_errors=["assessment_execution_failed"],
        )
