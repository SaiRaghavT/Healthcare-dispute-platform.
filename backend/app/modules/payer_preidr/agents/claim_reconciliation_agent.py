from collections.abc import Mapping
from typing import Any

from backend.app.modules.payer_preidr.graph.claim_reconciliation_graph import (
    claim_reconciliation_graph,
)


class ClaimReconciliationAgent:
    """Run the claim reconciliation workflow."""

    def run(
        self,
        dispute: Mapping[str, Any],
        document_result: Mapping[str, Any],
    ) -> dict[str, Any]:

        if not isinstance(dispute, Mapping):
            raise ValueError("A valid dispute dictionary is required.")

        if not isinstance(document_result, Mapping):
            raise ValueError("A valid document result dictionary is required.")

        result = claim_reconciliation_graph.invoke(
            {
                "dispute": dict(dispute),
                "document_result": dict(document_result),
            }
        )

        if result.get("error"):
            raise ValueError(result["error"])

        return result["reconciliation_result"]


claim_reconciliation_agent = ClaimReconciliationAgent()