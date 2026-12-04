"""Side-effect-free PY-15 LangGraph validation and strategy workflow."""
import logging
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import UUID

from pydantic import BaseModel, TypeAdapter, ValidationError

from .rules import default_config
from .schemas import (
    MAX_IDENTIFIER_LENGTH,
    MAX_REQUEST_BYTES,
    InitialOfferRecommendation,
    NegotiationAssessmentRequest,
    NegotiationAssessmentResponse,
    NegotiationCommunicationDraft,
    OfferRange,
    PY15Config,
    StrategyClass,
    revalidate,
)
from .service import assess_negotiation


logger = logging.getLogger(__name__)


class PY15State(TypedDict, total=False):
    payload: NegotiationAssessmentRequest | dict[str, Any]
    config: PY15Config | dict[str, Any] | None
    request: NegotiationAssessmentRequest
    validated_config: PY15Config
    response: dict[str, Any]


def _fallback(state, errors, internal=False):
    value = state.get("request", state.get("payload"))
    raw = value.__dict__ if isinstance(value, BaseModel) else value if isinstance(value, dict) else {}
    unavailable: list[str] = []

    def _retained(name, validator, sentinel):
        try:
            return validator(raw.get(name))
        except (ValueError, TypeError, ArithmeticError, RecursionError):
            unavailable.append(name)
            return sentinel

    def _identifier(candidate):
        if not isinstance(candidate, str) or len(candidate) > MAX_IDENTIFIER_LENGTH or not candidate.strip():
            raise ValueError("invalid identifier")
        return candidate.strip()

    def _parsed_timestamp(candidate):
        if not isinstance(candidate, (datetime, str)) or (
            isinstance(candidate, str) and len(candidate) > MAX_REQUEST_BYTES
        ):
            raise ValueError("timestamp unavailable")
        parsed = TypeAdapter(datetime).validate_python(candidate)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("timestamp timezone unavailable")
        return parsed

    dispute_id = _retained("dispute_id", _identifier, "unknown")
    assessment_id = _retained("assessment_id", TypeAdapter(UUID).validate_python, UUID(int=0))
    correlation_id = _retained("correlation_id", _identifier, "unknown")
    timestamp = _retained("assessment_timestamp", _parsed_timestamp, datetime(1970, 1, 1, tzinfo=timezone.utc))
    warnings = ["PY-15 could not complete; no action is authorized."]
    if unavailable:
        warnings.append(
            "Missing/invalid metadata uses explicit deterministic sentinel values, not authoritative identities or timestamps."
        )
    response = NegotiationAssessmentResponse(
        dispute_id=dispute_id,
        assessment_id=assessment_id,
        correlation_id=correlation_id,
        assessment_timestamp=timestamp,
        recommendation_status="VALIDATION_ERROR" if not internal else "REVIEW_REQUIRED",
        should_consider_negotiating=None,
        strategy=StrategyClass.NO_RECOMMENDATION,
        strategy_rule_id=None,
        strategy_rule_version=None,
        strategy_rule_source_reference=None,
        rationale=["No negotiation recommendation was made because evaluation did not complete."],
        factors=[],
        offer_range=OfferRange(
            status="UNAVAILABLE",
            missing_information=["assessment_unavailable"],
            explanation="Offer range unavailable because assessment did not complete.",
        ),
        initial_offer_recommendation=InitialOfferRecommendation(
            status="UNAVAILABLE",
            explanation="Offer recommendation unavailable because assessment did not complete.",
        ),
        counteroffer_evaluation=None,
        concession_assessment=None,
        negotiation_history=[],
        human_approved_offer=None,
        scenario_comparisons=[],
        communication_draft=NegotiationCommunicationDraft(),
        py05_qpa_context=None,
        py07_eligibility_context=None,
        py08_deadline_context=None,
        py11_batching_context=None,
        financial_context=None,
        py13_triage_context=None,
        prediction_status="UNAVAILABLE",
        prediction=None,
        human_review_required=True,
        human_review_reasons=["assessment_execution_failed" if internal else "validation_error"],
        escalation_required=False,
        escalation_reasons=[],
        next_actions=["Route for human review; do not take negotiation or financial action."],
        missing_information=unavailable,
        warnings=warnings,
        ruleset_version=default_config().ruleset_version,
        software_version=default_config().software_version,
        validation_errors=errors,
    )
    return response.model_dump(mode="json")


def build_py15_graph():
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY15State)

    def validate_request(state):
        try:
            request = revalidate(NegotiationAssessmentRequest, state.get("payload"))
            raw_config = state.get("config")
            config = default_config() if raw_config is None else revalidate(PY15Config, raw_config)
            return {"request": request, "validated_config": config}
        except ValidationError as exc:
            errors = [".".join(str(part) for part in item["loc"]) for item in exc.errors()]
            return {"response": _fallback(state, errors)}
        except (ValueError, TypeError, ArithmeticError, RecursionError):
            return {"response": _fallback(state, ["invalid_or_oversized_input"])}

    def evaluate(state):
        if "response" in state:
            return {}
        try:
            response = assess_negotiation(state["request"], state["validated_config"])
            return {"response": response.model_dump(mode="json")}
        except Exception:
            logger.exception("PY-15 assessment failed; returning a fail-closed result.")
            return {"response": _fallback(state, ["assessment_execution_failed"], internal=True)}

    graph.add_node("validate_request_and_configuration", validate_request)
    graph.add_node("evaluate_strategy_offer_and_review", evaluate)
    graph.add_edge(START, "validate_request_and_configuration")
    graph.add_edge("validate_request_and_configuration", "evaluate_strategy_offer_and_review")
    graph.add_edge("evaluate_strategy_offer_and_review", END)
    return graph.compile()
