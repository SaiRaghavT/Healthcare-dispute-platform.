"""Public PY-08 entry point."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .graph import _fallback, build_py08_graph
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
        code = "response_validation_error"
    except Exception:
        code = "assessment_execution_failed"
    return DeadlineAssessmentResponse.model_validate(_fallback(
        {"payload": payload}, [code], internal=True, code=code))
