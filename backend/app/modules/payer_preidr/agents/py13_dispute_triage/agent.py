"""Independently callable PY-13 entry point."""
from typing import Any
from .graph import build_py13_graph
from .schemas import PY13Config, TriageAssessmentRequest, TriageAssessmentResponse


def run_py13(payload: TriageAssessmentRequest | dict[str, Any],
             config: PY13Config | dict[str, Any] | None = None) -> TriageAssessmentResponse:
    """Prioritize a dispute from supplied context; this is decision support only."""
    result = build_py13_graph().invoke({"payload": payload, "config": config})
    return TriageAssessmentResponse.model_validate(result["response"])
