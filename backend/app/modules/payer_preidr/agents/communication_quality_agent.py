from collections.abc import Mapping
from typing import Any

from backend.app.modules.payer_preidr.graph.communication_quality_graph import (
    communication_quality_graph,
)
from backend.app.modules.payer_preidr.schemas.agent_results import (
    CommunicationQualityInput,
)


class CommunicationQualityAgent:
    """Run deterministic PY-10 checks and preserve any generated draft for review."""

    def __init__(self):
        self.graph = communication_quality_graph

    def evaluate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        request = CommunicationQualityInput.model_validate(payload)
        result = self.graph.invoke(
            request.model_dump(mode="python", exclude_unset=True)
        )
        if not isinstance(result.get("communication_quality_result"), dict):
            raise RuntimeError("Communication quality graph returned no result.")
        return result["communication_quality_result"]


communication_quality_agent = CommunicationQualityAgent()
