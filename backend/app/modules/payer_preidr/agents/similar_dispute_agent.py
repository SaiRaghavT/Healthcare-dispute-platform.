from collections.abc import Mapping
from typing import Any

from backend.app.modules.payer_preidr.graph.similar_dispute_graph import (
    similar_dispute_graph,
)
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.schemas.agent_results import SimilarDisputeInput


class SimilarDisputeAgent:
    """Compare a dispute with tenant-scoped historical disputes."""

    def __init__(self):
        self.graph = similar_dispute_graph

    def analyze(
        self,
        payload: Mapping[str, Any],
        organization_id: str,
    ) -> dict[str, Any]:
        request = SimilarDisputeInput.model_validate(payload)
        dispute_id = request.dispute.get("id")
        if not isinstance(dispute_id, str) or not dispute_id.strip():
            raise ValueError("A persisted dispute ID is required for similarity search.")
        historical_disputes = dispute_repository.find_historical_disputes(
            dispute_id=dispute_id,
            organization_id=organization_id,
        )
        result = self.graph.invoke(
            {
                **request.model_dump(mode="python"),
                "historical_disputes": historical_disputes,
            }
        )
        if not isinstance(result.get("similar_dispute_result"), dict):
            raise RuntimeError("Similar dispute graph returned no result.")
        return result["similar_dispute_result"]


similar_dispute_agent = SimilarDisputeAgent()
