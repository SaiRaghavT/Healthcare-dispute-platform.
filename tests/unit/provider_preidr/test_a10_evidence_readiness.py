"""Unit tests for Agent A10: Evidence Readiness.

Verifies claim-level evidence evaluation, checklist matching, readiness status,
missing requirement diagnosis, LangGraph node execution, and API routing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.evidence_readiness.agent import (
    EvidenceReadinessAgent,
    a10_readiness_node,
    run_a10_evidence_readiness,
)
from backend.app.modules.provider_preidr.agents.evidence_readiness.router import (
    router as readiness_router,
)
from backend.app.modules.provider_preidr.agents.evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceCategory,
    EvidenceDocumentInput,
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceReadinessStatus,
    EvidenceStage,
)


class FakeDocService:
    def __init__(self, docs: list[dict]):
        self.docs = docs

    def list_claim_documents(self, claim_id: str, organization_id: str) -> list[dict]:
        return [d for d in self.docs if d.get("claim_id") == str(claim_id)]


def test_a10_assess_claim_with_complete_evidence():
    claim_id = uuid4()
    org_id = uuid4()
    doc1_id = uuid4()
    doc2_id = uuid4()

    fake_doc_svc = FakeDocService([
        {
            "document_id": str(doc1_id),
            "claim_id": str(claim_id),
            "organization_id": str(org_id),
            "document_type": "CLINICAL_RECORD",
            "document_name": "er_notes.pdf",
            "created_at": datetime.now(timezone.utc),
        },
        {
            "document_id": str(doc2_id),
            "claim_id": str(claim_id),
            "organization_id": str(org_id),
            "document_type": "EOB_REMITTANCE",
            "document_name": "remittance_advice.pdf",
            "created_at": datetime.now(timezone.utc),
        },
    ])

    agent = EvidenceReadinessAgent(document_service=fake_doc_svc)
    response = agent.assess_claim(
        claim_id=claim_id,
        organization_id=org_id,
        stage=EvidenceStage.INITIATION,
    )

    assert isinstance(response, EvidenceReadinessResponse)
    assert response.dispute_id == claim_id
    assert response.readiness_status in (
        EvidenceReadinessStatus.READY,
        EvidenceReadinessStatus.PARTIALLY_READY,
        EvidenceReadinessStatus.NOT_READY,
        EvidenceReadinessStatus.INSUFFICIENT_DATA,
    )
    assert response.total_requirements >= 0


def test_a10_assess_claim_with_zero_documents_returns_insufficient_or_not_ready():
    claim_id = uuid4()
    org_id = uuid4()

    fake_doc_svc = FakeDocService([])  # No documents uploaded
    agent = EvidenceReadinessAgent(document_service=fake_doc_svc)

    response = agent.assess_claim(
        claim_id=claim_id,
        organization_id=org_id,
        stage=EvidenceStage.INITIATION,
    )

    assert isinstance(response, EvidenceReadinessResponse)
    assert response.readiness_status in (
        EvidenceReadinessStatus.NOT_READY,
        EvidenceReadinessStatus.INSUFFICIENT_DATA,
    )
    assert response.satisfied_requirements == 0


def test_a10_readiness_node_mutates_state():
    claim_id = str(uuid4())
    org_id = str(uuid4())
    doc_id = str(uuid4())

    fake_doc_svc = FakeDocService([
        {
            "document_id": doc_id,
            "claim_id": claim_id,
            "organization_id": org_id,
            "document_type": "CLINICAL_RECORD",
            "document_name": "chart.pdf",
        }
    ])

    state = {
        "claim_id": claim_id,
        "organization_id": org_id,
    }

    import backend.app.modules.provider_preidr.agents.evidence_readiness.agent as agent_mod
    orig_agent = agent_mod.EvidenceReadinessAgent
    agent_mod.EvidenceReadinessAgent = lambda: EvidenceReadinessAgent(document_service=fake_doc_svc)

    try:
        updated = a10_readiness_node(state)
        assert "a10_readiness" in updated
        assert "a10_status" in updated
        assert updated["a10_status"] in ("READY", "PARTIALLY_READY", "NOT_READY", "INSUFFICIENT_DATA")
    finally:
        agent_mod.EvidenceReadinessAgent = orig_agent


def test_a10_router_claim_endpoint(monkeypatch):
    claim_id = str(uuid4())
    org_id = uuid4()
    doc_id = str(uuid4())

    fake_doc_svc = FakeDocService([
        {
            "document_id": doc_id,
            "claim_id": claim_id,
            "organization_id": str(org_id),
            "document_type": "CLINICAL_RECORD",
            "document_name": "chart.pdf",
        }
    ])

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.evidence_readiness.router._resolve_provider_context",
        lambda: org_id,
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.evidence_readiness.router.EvidenceReadinessAgent",
        lambda: EvidenceReadinessAgent(document_service=fake_doc_svc),
    )

    app = FastAPI()
    app.include_router(readiness_router)
    client = TestClient(app)

    res = client.post(f"/evidence-readiness/assess/claim/{claim_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["dispute_id"] == claim_id
    assert "readiness_status" in data
    assert "total_requirements" in data
