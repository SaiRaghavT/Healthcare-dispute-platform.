"""Public PY-12 entry point."""
from typing import Any
from .graph import build_py12_graph
from .schemas import FinancialAssessmentRequest, FinancialAssessmentResponse, PY12Config


def run_py12(payload: FinancialAssessmentRequest | dict[str, Any],
             config: PY12Config | dict[str, Any] | None = None) -> FinancialAssessmentResponse:
    """Calculate traceable scenario exposure; this function authorizes no action."""
    result = build_py12_graph().invoke({"payload": payload, "config": config})
    return FinancialAssessmentResponse.model_validate(result["response"])
