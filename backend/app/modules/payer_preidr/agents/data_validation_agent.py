from collections.abc import Mapping
from typing import Any, Optional

from backend.app.modules.payer_preidr.graph.data_validation_graph import (
    data_validation_graph,
)


class DataValidationAgent:
    """
    PY-04: Data Validation Agent.

    Responsibilities:
    1. Accept a complete or partial dispute package (dispute, document_result, reconciliation_result).
    2. Check Completeness (mandatory dispute fields and supporting document presence).
    3. Check Formats (IDs, ISO dates, non-negative amounts, ICD-10 diagnosis codes, CPT/HCPCS procedure codes).
    4. Check Consistency (chronological order of dates, dispute vs document claim ID/service date).
    5. Check Conflicts (financial balance equations, cross-source amount discrepancies, reconciliation issues).
    6. Return structured validation summary with categorized issues and actionable recommendations.
    """

    def __init__(self):
        self.graph = data_validation_graph

    def validate(
        self,
        dispute: Mapping[str, Any],
        document_result: Optional[Mapping[str, Any]] = None,
        reconciliation_result: Optional[Mapping[str, Any]] = None,
    ) -> dict[str, Any]:
        """
        Validate the dispute package using the LangGraph workflow.

        Args:
            dispute: Dispute intake submission dictionary (PY-01 format).
            document_result: Optional extracted document intelligence dictionary (PY-02 format).
            reconciliation_result: Optional claim reconciliation dictionary (PY-03 format).

        Returns:
            Structured validation outcome with status, summary, and categorized issues.

        Raises:
            ValueError: If input is invalid.
        """
        if not isinstance(dispute, Mapping):
            raise ValueError("A valid dispute dictionary is required.")

        if document_result is not None and not isinstance(document_result, Mapping):
            raise ValueError("document_result must be a dictionary when provided.")

        if reconciliation_result is not None and not isinstance(reconciliation_result, Mapping):
            raise ValueError("reconciliation_result must be a dictionary when provided.")

        initial_state = {
            "dispute": dict(dispute),
            "document_result": dict(document_result) if document_result is not None else None,
            "reconciliation_result": (
                dict(reconciliation_result) if reconciliation_result is not None else None
            ),
        }

        result = self.graph.invoke(initial_state)

        if result.get("error"):
            raise ValueError(result["error"])

        return result["validation_result"]


# Reusable agent instance for application integration.
data_validation_agent = DataValidationAgent()
