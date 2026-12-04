from collections.abc import Mapping
from typing import Any

from backend.app.core.llm import LLMConfigurationError, get_shared_embedding_service
from backend.app.modules.payer_preidr.graph.similar_dispute_graph import (
    similar_dispute_graph,
)
from backend.app.modules.payer_preidr.repositories import dispute_repository
from backend.app.modules.payer_preidr.schemas.agent_results import SimilarDisputeInput


class SimilarDisputeAgent:
    """Compare a dispute with tenant-scoped historical disputes using AI embeddings & similarity analysis."""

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
        historical_embeddings: dict[str, dict[str, Any]] = {}
        try:
            emb_service = get_shared_embedding_service()
            if emb_service.is_enabled and emb_service.config.model:
                candidate_ids = [dispute_id] + [
                    str(item["id"])
                    for item in historical_disputes
                    if isinstance(item, Mapping) and item.get("id")
                ]
                historical_embeddings = dispute_repository.get_dispute_embeddings(
                    organization_id=organization_id,
                    dispute_ids=candidate_ids,
                    embedding_model=emb_service.config.model,
                )
        except (LLMConfigurationError, Exception):
            historical_embeddings = {}

        result = self.graph.invoke(
            {
                **request.model_dump(mode="python"),
                "historical_disputes": historical_disputes,
                "historical_embeddings": historical_embeddings,
                "organization_id": organization_id,
            }
        )
        if not isinstance(result.get("similar_dispute_result"), dict):
            raise RuntimeError("Similar dispute graph returned no result.")
        return result["similar_dispute_result"]


similar_dispute_agent = SimilarDisputeAgent()
