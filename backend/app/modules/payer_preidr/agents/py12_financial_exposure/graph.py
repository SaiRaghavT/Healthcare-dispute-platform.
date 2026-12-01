"""Side-effect-free LangGraph boundary for PY-12."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID

from pydantic import ValidationError

from .rules import default_config
from .schemas import (
    AssessmentStatus,
    FinancialAssessmentRequest,
    FinancialAssessmentResponse,
    MAX_IDENTIFIER_LENGTH,
    PY12Config,
    bounded_request,
    revalidate,
)
from .service import assess_financial_exposure


class PY12State(TypedDict, total=False):
    payload: FinancialAssessmentRequest | dict[str, Any]
    config: PY12Config | dict[str, Any] | None
    request: FinancialAssessmentRequest
    validated_config: PY12Config
    response: dict[str, Any]


def _safe_raw_identifier(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if (
        isinstance(value, str)
        and value.strip()
        and len(value.strip()) <= MAX_IDENTIFIER_LENGTH
        and not any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    ):
        return value.strip()
    return "unknown"


def _fallback(state: PY12State, errors: list[str], internal: bool = False) -> dict[str, Any]:
    raw = state.get("payload") if isinstance(state.get("payload"), dict) else {}
    try:
        req = revalidate(FinancialAssessmentRequest, state.get("payload"))
        identity = {
            "dispute_id": req.dispute_id,
            "assessment_id": req.assessment_id,
            "correlation_id": req.correlation_id,
            "assessment_timestamp": req.assessment_timestamp,
            "currency": req.financials.currency,
        }
    except Exception:
        identity = {
            "dispute_id": _safe_raw_identifier(raw, "dispute_id"),
            "assessment_id": UUID("00000000-0000-0000-0000-000000000000"),
            "correlation_id": _safe_raw_identifier(raw, "correlation_id"),
            "currency": "XXX",
            "assessment_timestamp": datetime.now(timezone.utc),
        }
    response = FinancialAssessmentResponse(
        **identity,
        status=AssessmentStatus.UNKNOWN,
        current_payment_total=None,
        baseline_exposure=None,
        remaining_disputed_amount=None,
        scenarios=[],
        calculations=[],
        missing_information=[],
        warnings=["PY-12 could not complete the assessment; human review is required."],
        human_review_required=True,
        human_review_reasons=["assessment_execution_failed" if internal else "validation_error"],
        prediction_status="UNAVAILABLE",
        limitations=["Assessment could not be calculated."],
        validation_errors=errors,
    )
    return response.model_dump(mode="json")


def build_py12_graph():
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY12State)

    def validate(state: PY12State):
        try:
            payload = state.get("payload")
            if isinstance(payload, dict):
                bounded_request(payload)
            req = revalidate(FinancialAssessmentRequest, payload)
            raw_config = state.get("config")
            if raw_config is None:
                config = default_config()
            else:
                if isinstance(raw_config, dict):
                    bounded_request(raw_config)
                config = revalidate(PY12Config, raw_config)
            return {"request": req, "validated_config": config}
        except ValidationError as exc:
            return {"response": _fallback(state, [".".join(str(x) for x in e["loc"]) for e in exc.errors()])}
        except ValueError:
            return {"response": _fallback(state, ["request_or_config_bounds_exceeded"])}

    def calculate(state: PY12State):
        if "response" in state:
            return {}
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
