"""Side-effect-free LangGraph boundary for PY-12."""
from typing import Any, TypedDict
from datetime import datetime, timezone
from pydantic import ValidationError
from .rules import default_config
from .schemas import AssessmentStatus, FinancialAssessmentRequest, FinancialAssessmentResponse, PY12Config
from .service import assess_financial_exposure


class PY12State(TypedDict, total=False):
    payload: FinancialAssessmentRequest | dict[str, Any]
    config: PY12Config | dict[str, Any] | None
    request: FinancialAssessmentRequest
    validated_config: PY12Config
    response: dict[str, Any]


def _fallback(state, errors, internal=False):
    raw = state.get("payload") if isinstance(state.get("payload"), dict) else {}
    try:
        req = FinancialAssessmentRequest.model_validate(state.get("payload"))
        identity = dict(dispute_id=req.dispute_id, assessment_id=req.assessment_id,
                        correlation_id=req.correlation_id, assessment_timestamp=req.assessment_timestamp,
                        currency=req.financials.currency)
    except Exception:
        identity = dict(dispute_id=raw.get("dispute_id") or "unknown", assessment_id="00000000-0000-0000-0000-000000000000",
                        correlation_id=raw.get("correlation_id") or "unknown", currency="XXX",
                        assessment_timestamp=datetime.now(timezone.utc))
    response = FinancialAssessmentResponse(**identity, status=AssessmentStatus.UNKNOWN,
        current_payment_total=None, baseline_exposure=None, remaining_disputed_amount=None,
        scenarios=[], calculations=[], missing_information=[],
        warnings=["PY-12 could not complete the assessment; human review is required."],
        human_review_required=True, human_review_reasons=["assessment_execution_failed" if internal else "validation_error"],
        prediction_status="UNAVAILABLE", limitations=["Assessment could not be calculated."], validation_errors=errors)
    return response.model_dump(mode="json")


def build_py12_graph():
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(PY12State)

    def validate(state):
        try:
            req = FinancialAssessmentRequest.model_validate(state.get("payload"))
            config = default_config() if state.get("config") is None else PY12Config.model_validate(state["config"])
            return {"request": req, "validated_config": config}
        except ValidationError as exc:
            return {"response": _fallback(state, [".".join(str(x) for x in e["loc"]) for e in exc.errors()])}

    def calculate(state):
        if "response" in state: return {}
        try:
            return {"response": assess_financial_exposure(state["request"], state["validated_config"]).model_dump(mode="json")}
        except Exception:
            return {"response": _fallback(state, ["assessment_execution_failed"], internal=True)}

    graph.add_node("validate_request", validate)
    graph.add_node("calculate_and_build_response", calculate)
    graph.add_edge(START, "validate_request")
    graph.add_edge("validate_request", "calculate_and_build_response")
    graph.add_edge("calculate_and_build_response", END)
    return graph.compile()
