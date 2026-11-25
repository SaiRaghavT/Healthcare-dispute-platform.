"""PY-08: Deadline & Compliance Agent."""

from collections.abc import Mapping, Sequence
from typing import Any

from backend.app.modules.payer_preidr.graph.deadline_compliance_graph import (
    deadline_compliance_graph,
)


class DeadlineComplianceAgent:
    """Run deterministic PY-08 Deadline & Compliance monitoring."""

    def __init__(self):
        self.graph = deadline_compliance_graph

    def evaluate(
        self,
        *,
        dispute: Mapping[str, Any],
        document_result: Mapping[str, Any] | None = None,
        document_results: Sequence[Mapping[str, Any]] | None = None,
        reconciliation_result: Mapping[str, Any] | None = None,
        validation_result: Mapping[str, Any] | None = None,
        qpa_validation_result: Mapping[str, Any] | None = None,
        payment_validation_result: Mapping[str, Any] | None = None,
        eligibility_pathway_result: Mapping[str, Any] | None = None,
        deadline_input: Mapping[str, Any] | None = None,
        deadline_rules: Mapping[str, Any] | None = None,
        crm_events: Sequence[Mapping[str, Any]] | None = None,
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
            ("eligibility_pathway_result", eligibility_pathway_result),
            ("deadline_input", deadline_input),
            ("deadline_rules", deadline_rules),
        ):
            if value is not None:
                if not isinstance(value, Mapping):
                    raise ValueError(f"A valid {name} mapping is required.")
                state[name] = dict(value)
        if document_results is not None:
            state["document_results"] = [dict(doc) for doc in document_results]
        if crm_events is not None:
            state["crm_events"] = [dict(ev) for ev in crm_events]

        result = self.graph.invoke(state)
        if result.get("error"):
            raise ValueError(result["error"])
        output = result.get("deadline_compliance_result")
        if not isinstance(output, dict):
            raise RuntimeError("Deadline and compliance graph returned no result.")
        return output


deadline_compliance_agent = DeadlineComplianceAgent()
