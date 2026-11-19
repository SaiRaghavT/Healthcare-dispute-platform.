"""Agent A10: Evidence Readiness Agent.

Evaluates evidence completeness, missing documentation, and checklist readiness
for downstream Federal IDR eligibility (A05), statutory deadlines (A06),
and BATNA/negotiation strategy (A13).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from backend.app.modules.provider_preidr.agents.evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceCategory,
    EvidenceDocumentInput,
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.services.document_processing.document_service import (
    DocumentService,
)
from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_matcher import (
    RetrievedEvidenceChunk,
)
from backend.app.modules.provider_preidr.services.evidence_readiness.evidence_service import (
    EvidenceReadinessService,
)


_CATEGORY_MAP: dict[str, EvidenceCategory] = {
    "CLINICAL_RECORD": EvidenceCategory.CLINICAL,
    "CLINICAL": EvidenceCategory.CLINICAL,
    "MEDICAL_RECORD": EvidenceCategory.CLINICAL,
    "PRIOR_AUTHORIZATION": EvidenceCategory.NETWORK_NEGOTIATION,
    "EOB": EvidenceCategory.PAYMENT,
    "EOB_REMITTANCE": EvidenceCategory.PAYMENT,
    "PAYMENT": EvidenceCategory.PAYMENT,
    "DENIAL_LETTER": EvidenceCategory.CORRESPONDENCE,
    "APPEAL_RESPONSE": EvidenceCategory.CORRESPONDENCE,
    "CONTRACT_DOCUMENT": EvidenceCategory.CONTRACT,
    "CONTRACT": EvidenceCategory.CONTRACT,
    "MEDICAL_NECESSITY": EvidenceCategory.CLINICAL,
    "QPA": EvidenceCategory.QPA,
    "CASE_PACKET": EvidenceCategory.OTHER,
}


def _map_category(doc_type: str) -> EvidenceCategory:
    clean = doc_type.strip().upper()
    return _CATEGORY_MAP.get(clean, EvidenceCategory.OTHER)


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
        """Evaluate evidence readiness for a canonical claim using its associated documents."""
        raw_docs = self.doc_service.list_claim_documents(
            claim_id=str(claim_id),
            organization_id=str(organization_id),
        )

        doc_inputs: list[EvidenceDocumentInput] = []
        chunks: list[RetrievedEvidenceChunk] = []

        for d in raw_docs:
            doc_id = UUID(str(d["document_id"]))
            raw_type = d.get("document_type", "OTHER")
            category = _map_category(raw_type)

            doc_inputs.append(
                EvidenceDocumentInput(
                    document_id=doc_id,
                    dispute_id=claim_id,
                    file_name=d.get("document_name", "document.pdf"),
                    mime_type=d.get("mime_type", "application/pdf"),
                    document_type=raw_type,
                    processing_status=DocumentProcessingStatus.PROCESSED,
                    available_categories=[category],
                    extracted_metadata=d.get("metadata") or {},
                    created_at=d.get("created_at") or datetime.now(timezone.utc),
                )
            )

            # Generate structured evidence chunk for checklist evaluation
            doc_name = d.get("document_name", "document")
            chunks.append(
                RetrievedEvidenceChunk(
                    document_id=str(doc_id),
                    page_number=1,
                    chunk_id=f"chunk_{doc_id}_1",
                    chunk_index=0,
                    text=f"Document name: {doc_name}. Type: {raw_type}. Category: {category.value}",
                    relevance_score=1.0,
                )
            )

        request = EvidenceReadinessRequest(
            dispute_id=claim_id,  # Use claim_id as the evaluation scope root
            stage=stage,
            service_type=service_type,
            include_optional_requirements=include_optional,
        )

        return self.service.assess(
            request=request,
            documents=doc_inputs,
            chunks=chunks,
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
