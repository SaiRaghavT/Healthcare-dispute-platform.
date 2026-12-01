"""Independently callable PY-11 public entry point."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .graph import build_py11_graph, _fallback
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
        code = 'response_validation_error'
    except Exception:
        code = 'assessment_execution_failed'
    return BatchAssessmentResponse.model_validate(_fallback({'payload': payload}, [code], internal=True, code=code))
