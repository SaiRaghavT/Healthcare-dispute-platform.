"""Public standalone PY-15 entry point."""
from typing import Any

from .graph import build_py15_graph
from .schemas import NegotiationAssessmentRequest, NegotiationAssessmentResponse, PY15Config


def run_py15(payload: NegotiationAssessmentRequest | dict[str, Any],
             config: PY15Config | dict[str, Any] | None = None) -> NegotiationAssessmentResponse:
    """Return a typed strategy recommendation; execution and approvals remain external."""
    result = build_py15_graph().invoke({"payload": payload, "config": config})
    return NegotiationAssessmentResponse.model_validate(result["response"])
