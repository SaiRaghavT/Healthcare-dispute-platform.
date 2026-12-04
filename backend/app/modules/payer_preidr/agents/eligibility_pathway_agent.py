"""PY-07: Eligibility & Pathway Agent."""

from collections.abc import Mapping
from typing import Any

from backend.app.modules.payer_preidr.graph.eligibility_pathway_graph import (
    eligibility_pathway_graph,
)


class EligibilityPathwayAgent:
    """Run deterministic PY-07 Federal IDR Eligibility & Pathway determination."""

    def __init__(self):
        self.graph = eligibility_pathway_graph

    def evaluate(
        self,
        *,
        dispute: Mapping[str, Any],
        document_result: Mapping[str, Any] | None = None,
        document_results: list[Mapping[str, Any]] | None = None,
        reconciliation_result: Mapping[str, Any] | None = None,
        validation_result: Mapping[str, Any] | None = None,
        qpa_validation_result: Mapping[str, Any] | None = None,
        payment_validation_result: Mapping[str, Any] | None = None,
        eligibility_input: Mapping[str, Any] | None = None,
        eligibility_rules: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(dispute, Mapping):
            raise ValueError("A valid dispute mapping is required.")

        state: dict[str, Any] = {"dispute": dict(dispute)}
        for name, value in (
            ("document_result", document_result),
            ("reconciliation_result", reconciliation_result),
            ("validation_result", validation_result),
            ("qpa_validation_result", qpa_validation_result),
            ("payment_validation_result", payment_validation_result),
            ("eligibility_input", eligibility_input),
            ("eligibility_rules", eligibility_rules),
        ):
            if value is not None:
                if not isinstance(value, Mapping):
                    raise ValueError(f"A valid {name} mapping is required.")
                state[name] = dict(value)
        if document_results is not None:
            state["document_results"] = [dict(doc) for doc in document_results]

        result = self.graph.invoke(state)
        if result.get("error"):
            raise ValueError(result["error"])
        output = result.get("eligibility_pathway_result")
        if not isinstance(output, dict):
            raise RuntimeError("Eligibility and pathway graph returned no result.")
        return output


eligibility_pathway_agent = EligibilityPathwayAgent()
