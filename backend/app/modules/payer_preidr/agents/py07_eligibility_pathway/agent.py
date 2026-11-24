"""Public PY-07 entry point."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .graph import _fallback_response, build_py07_graph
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
        # Preserve identifiers without exposing malformed responses or submitted values.
        return EligibilityAssessmentResponse.model_validate(_fallback_response(
            {"payload": payload}, ["response_validation_error: graph response failed schema validation"],
            internal=True, code="response_validation_error",
        ))
    except Exception:
        # Keep internal exception details and stack traces out of the public response.
        return EligibilityAssessmentResponse.model_validate(_fallback_response(
            {"payload": payload}, ["assessment_execution_failed: PY-07 execution failed"],
            internal=True, code="assessment_execution_failed",
        ))
