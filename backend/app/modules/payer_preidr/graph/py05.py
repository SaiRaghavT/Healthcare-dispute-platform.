"""One-node LangGraph wrapper for PY-05; intentionally not a full agent graph."""

from typing import TypedDict

from pydantic import ValidationError

from ..agents.py05_qpa_validation import run_py05
from ..qpa_schemas import (
    PY05GraphError,
    DEFAULT_PY05_RULE_VERSION,
    QPAFinding,
    QPAValidationConfig,
    QPAValidationInput,
    QPAValidationOutput,
)

class PY05State(TypedDict, total=False):
    qpa_validation_input: QPAValidationInput | dict[str, object]
    qpa_validation_config: QPAValidationConfig | dict[str, object]
    qpa_validation_result: dict[str, object]
    error: dict[str, str]


def _failure_result(code: str, message: str, rule_version: str = DEFAULT_PY05_RULE_VERSION) -> dict[str, object]:
    return QPAValidationOutput(
        status="unknown",
        claim_number="",
        findings=[QPAFinding(code=code, status="unknown", message=message)],
        human_review_required=True,
        rule_version=rule_version,
    ).model_dump(mode="json")


def _validate_node(state: PY05State) -> PY05State:
    try:
        payload = QPAValidationInput.model_validate(state["qpa_validation_input"])
        config = QPAValidationConfig.model_validate(state.get("qpa_validation_config", {}))
    except (KeyError, ValidationError):
        return {
            "qpa_validation_result": _failure_result(
                "input_invalid", "PY-05 input or configuration failed schema validation."
            ),
            "error": PY05GraphError(
                category="validation_error", message="PY-05 input or configuration failed schema validation."
            ).model_dump(),
        }

    try:
        result = run_py05(payload, config).model_dump(mode="json")
        return {"qpa_validation_result": result}
    except Exception:
        return {
            "qpa_validation_result": _failure_result(
                "system_error", "PY-05 could not complete validation; human review is required.", config.rule_version
            ),
            "error": PY05GraphError(
                category="system_error", message="PY-05 could not complete validation; human review is required."
            ).model_dump(),
        }


def build_py05_graph():
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(PY05State)
    graph.add_node("py05_qpa_validation", _validate_node)
    graph.add_edge(START, "py05_qpa_validation")
    graph.add_edge("py05_qpa_validation", END)
    return graph.compile()
