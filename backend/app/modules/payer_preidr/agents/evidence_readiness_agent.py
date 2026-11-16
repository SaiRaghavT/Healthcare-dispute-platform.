from collections.abc import Mapping
from typing import Any

from backend.app.modules.payer_preidr.graph.evidence_readiness_graph import (
    evidence_readiness_graph,
)
from backend.app.modules.payer_preidr.schemas.agent_results import (
    EvidenceReadinessInput,
)


class EvidenceReadinessAgent:
    """Run deterministic, configurable PY-09 evidence assessment."""

    def __init__(self):
        self.graph = evidence_readiness_graph

    def assess(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        request = EvidenceReadinessInput.model_validate(payload)
        result = self.graph.invoke(
            request.model_dump(mode="python", exclude_unset=True)
        )
        if not isinstance(result.get("evidence_readiness_result"), dict):
            raise RuntimeError("Evidence readiness graph returned no result.")
        return result["evidence_readiness_result"]


evidence_readiness_agent = EvidenceReadinessAgent()
