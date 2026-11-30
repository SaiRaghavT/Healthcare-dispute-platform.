"""Agent A10: Evidence Readiness Agent.

Evaluates evidence completeness, missing documentation, and checklist readiness
for downstream Federal IDR eligibility (A05), statutory deadlines (A06),
and BATNA/negotiation strategy (A13).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceReadinessStatus,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.document_service import (
    DocumentService,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_checklist import (
    CHECKLIST_VERSION,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_service import (
    EvidenceReadinessService,
)


class EvidenceReadinessAgent:
    """Agent A10 orchestrator for evidence readiness assessment."""

    def __init__(
        self,
        evidence_service: EvidenceReadinessService | None = None,
        document_service: DocumentService | None = None,
    ) -> None:
        self.service = evidence_service or EvidenceReadinessService()
        self.doc_service = document_service or DocumentService()

    def assess_claim(
        self,
        *,
        claim_id: UUID,
        organization_id: UUID,
        stage: EvidenceStage = EvidenceStage.INITIATION,
        service_type: str | None = None,
        include_optional: bool = True,
    ) -> EvidenceReadinessResponse:
        """Evaluate evidence readiness for a canonical claim using claim-scoped A09 evidence."""
        try:
            doc_records = self.doc_service.list_claim_documents(
                organization_id=str(organization_id),
                claim_id=str(claim_id),
            )
        except Exception:
            doc_records = []

        return self.service.assess_claim(
            claim_id=claim_id,
            organization_id=organization_id,
            stage=stage,
            service_type=service_type,
            include_optional=include_optional,
            document_records=doc_records,
        )

    def assess_dispute(
        self,
        *,
        request: EvidenceReadinessRequest,
        organization_id: UUID,
    ) -> EvidenceReadinessResponse:
        """Evaluate evidence readiness for an existing dispute case."""
        return self.service.assess_dispute(
            request=request,
            organization_id=organization_id,
        )


def run_a10_evidence_readiness(
    *,
    claim_id: UUID,
    organization_id: UUID,
    stage: EvidenceStage = EvidenceStage.INITIATION,
    service_type: str | None = None,
    include_optional: bool = True,
    service: EvidenceReadinessService | None = None,
) -> EvidenceReadinessResponse:
    """Convenience runner for A10 Evidence Readiness assessment."""
    agent = EvidenceReadinessAgent(evidence_service=service)
    return agent.assess_claim(
        claim_id=claim_id,
        organization_id=organization_id,
        stage=stage,
        service_type=service_type,
        include_optional=include_optional,
    )


def a10_readiness_node(state: dict[str, Any]) -> dict[str, Any]:
    """LangGraph node callable for A10 Evidence Readiness."""
    claim_id_raw = state.get("claim_id")
    org_id_raw = state.get("organization_id")

    if not claim_id_raw or not org_id_raw:
        return state

    claim_id = UUID(str(claim_id_raw))
    org_id = UUID(str(org_id_raw))
    agent = EvidenceReadinessAgent()

    response = agent.assess_claim(
        claim_id=claim_id,
        organization_id=org_id,
    )

    state["a10_readiness"] = response.model_dump(mode="json")
    state["a10_status"] = response.readiness_status.value
    return state
