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
        """Return an explicit unresolved result until claim-scoped A09 evidence exists.

        Claim document metadata alone is not extracted evidence. The current
        retrieval contract supplies dispute-scoped Qdrant chunks, so this path
        must not fabricate pages, chunks, or successful processing status.
        """
        return EvidenceReadinessResponse(
            assessment_id=uuid4(),
            dispute_id=claim_id,
            stage=stage,
            readiness_status=EvidenceReadinessStatus.INSUFFICIENT_DATA,
            total_requirements=0,
            satisfied_requirements=0,
            missing_requirements=0,
            incomplete_requirements=0,
            review_required_count=0,
            findings=[],
            document_processing_findings=[],
            evaluated_document_ids=[],
            checklist_version=CHECKLIST_VERSION,
            assessed_at=datetime.now(timezone.utc),
            limitations=[
                "Claim-scoped evidence retrieval is unavailable. "
                "A10 requires actual A09 extraction results and source references.",
                "No readiness conclusion can be drawn until claim-scoped "
                "document and chunk retrieval is implemented.",
            ],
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
