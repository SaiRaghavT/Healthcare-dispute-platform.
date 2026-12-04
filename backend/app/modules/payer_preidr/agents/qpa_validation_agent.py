"""PY-05: QPA Validation Agent."""

from collections.abc import Mapping
from decimal import DecimalException
from typing import Any

from backend.app.modules.payer_preidr.graph.qpa_validation_graph import (
    qpa_validation_graph,
)


class QPAValidationAgent:
    """Run deterministic PY-05 Qualifying Payment Amount (QPA) validation."""

    def __init__(self):
        self.graph = qpa_validation_graph

    def validate(
        self,
        *,
        dispute: Mapping[str, Any],
        document_result: Mapping[str, Any] | None = None,
        document_results: list[Mapping[str, Any]] | None = None,
        reconciliation_result: Mapping[str, Any] | None = None,
        validation_result: Mapping[str, Any] | None = None,
        payment_validation_result: Mapping[str, Any] | None = None,
        qpa_input: Mapping[str, Any] | None = None,
        qpa_rules: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(dispute, Mapping):
            raise ValueError("A valid dispute mapping is required.")

        state: dict[str, Any] = {"dispute": dict(dispute)}
        for name, value in (
            ("document_result", document_result),
            ("reconciliation_result", reconciliation_result),
            ("validation_result", validation_result),
            ("payment_validation_result", payment_validation_result),
            ("qpa_input", qpa_input),
            ("qpa_rules", qpa_rules),
        ):
            if value is not None:
                if not isinstance(value, Mapping):
                    raise ValueError(f"A valid {name} mapping is required.")
                state[name] = dict(value)
        if document_results is not None:
            state["document_results"] = [dict(doc) for doc in document_results]

        try:
            result = self.graph.invoke(state)
        except (DecimalException, TypeError, ValueError):
            raise ValueError("QPA validation inputs could not be processed.") from None

        if result.get("error"):
            raise ValueError(result["error"])
        output = result.get("qpa_validation_result")
        if not isinstance(output, dict):
            raise RuntimeError("QPA validation graph returned no result.")
        return output


qpa_validation_agent = QPAValidationAgent()
