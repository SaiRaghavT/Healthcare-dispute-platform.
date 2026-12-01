"""Unit tests for Agent A10: Evidence Readiness.

Verifies claim-level evidence evaluation, checklist matching, readiness status,
missing requirement diagnosis, LangGraph node execution, and API routing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.agent import (
    EvidenceReadinessAgent,
    a10_readiness_node,
    run_a10_evidence_readiness,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.router import (
    router as readiness_router,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceCategory,
    EvidenceDocumentInput,
    EvidenceReadinessRequest,
    EvidenceReadinessReviewRequest,
    EvidenceReadinessResponse,
    EvidenceReadinessStatus,
    EvidenceRequirementFinding,
    EvidenceRequirementReview,
    EvidenceRequirementStatus,
    EvidenceSourceReference,
    EvidenceSeverity,
    EvidenceReviewDecisionStatus,
    EvidenceStage,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_checklist import (
    CMS_SOURCES,
    get_evidence_checklist,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_evaluator import (
    EvidenceMatch,
    evaluate_requirement,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_service import (
    EvidenceReadinessService,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_review_repository import (
    EvidenceReviewRepository,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_matcher import (
    RetrievedEvidenceChunk,
    match_evidence,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalService,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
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


def test_a10_claim_assessment_does_not_fabricate_documents_or_chunks():
    response = EvidenceReadinessAgent(document_service=FakeDocService([])).assess_claim(
        claim_id=uuid4(),
        organization_id=uuid4(),
        stage=EvidenceStage.INITIATION,
    )

    assert response.readiness_status == EvidenceReadinessStatus.INSUFFICIENT_DATA
    assert response.evaluated_document_ids == []
    assert response.findings
    assert all(
        finding.status == EvidenceRequirementStatus.MISSING and not finding.matched_documents
        for finding in response.findings
    )
    assert response.limitations


def test_a10_keyword_candidate_requires_review_and_cannot_satisfy_requirement():
    requirement = next(
        item
        for item in get_evidence_checklist(
            stage=EvidenceStage.INITIATION,
            include_optional=False,
        )
        if item.requirement_code == "IDR_INITIATION_QPA"
    )
    document = EvidenceDocumentInput(
        document_id=uuid4(),
        dispute_id=uuid4(),
        processing_status=DocumentProcessingStatus.PROCESSED,
    )
    chunk = RetrievedEvidenceChunk(
        document_id=str(document.document_id),
        page_number=1,
        chunk_id="source-qpa-page-1",
        chunk_index=0,
        text="The QPA is listed for the disputed service.",
    )

    matches = match_evidence(
        requirements=[requirement],
        documents=[document],
        chunks=[chunk],
    )
    finding = evaluate_requirement(requirement, matches)

    assert len(matches) == 1
    assert matches[0].source_reference is not None
    assert matches[0].requires_review is True
    assert finding.status.value == "REQUIRES_REVIEW"
    assert finding.status.value != "SATISFIED"


def test_a10_only_explicit_complete_traceable_match_can_satisfy_requirement():
    requirement = next(
        item
        for item in get_evidence_checklist(
            stage=EvidenceStage.INITIATION,
            include_optional=False,
        )
        if item.requirement_code == "IDR_INITIATION_QPA"
    )
    document_id = uuid4()
    match = EvidenceMatch(
        requirement_code=requirement.requirement_code,
        source_reference=EvidenceSourceReference(
            document_id=document_id,
            page_number=1,
            chunk_id="reviewed-qpa-page-1",
            chunk_index=0,
            source_text="QPA reviewed source excerpt",
        ),
        evidence_text="QPA reviewed source excerpt",
        is_relevant=True,
        is_complete=True,
        is_readable=True,
    )

    finding = evaluate_requirement(requirement, [match])

    assert finding.status.value == "SATISFIED"


def test_a10_checklist_items_include_stage_specific_cms_source_mapping():
    expected_stages = (
        EvidenceStage.INITIATION,
        EvidenceStage.ENTITY_SELECTION,
        EvidenceStage.OFFER_SUBMISSION,
    )

    for stage in expected_stages:
        requirements = get_evidence_checklist(
            stage=stage,
            service_type="air_ambulance",
            include_optional=True,
        )
        assert requirements
        for requirement in requirements:
            assert requirement.cms_source_title == CMS_SOURCES[stage]["title"]
            assert requirement.cms_source_version == CMS_SOURCES[stage]["version"]
            assert requirement.cms_source_url == CMS_SOURCES[stage]["url"]
            assert requirement.cms_source_section
            assert requirement.cms_source_page is not None


def test_a10_retrieval_uses_persisted_a09_result_and_scoped_chunks():
    dispute_id = uuid4()
    organization_id = uuid4()
    document_id = uuid4()
    a09_result = {
        "processing_status": "PARTIAL",
        "classification": "EOB",
        "classification_confidence": "0.97",
        "extracted_entities": [
            {
                "field_name": "qpa",
                "extracted_value": "725.00",
                "page_number": 1,
                "source_context": "QPA listed for the disputed service.",
            }
        ],
        "financial_validation": {"is_valid": True},
        "page_count": 2,
        "indexed_chunk_count": 1,
        "processing_warnings": ["NO_INDEXED_CHUNKS"],
    }

    class Repository:
        def find_by_dispute_id(self, *, dispute_id, organization_id):
            assert dispute_id == str(dispute_id_value)
            assert organization_id == str(organization_id_value)
            return [{
                "document_id": document_id_value,
                "organization_id": organization_id_value,
                "dispute_id": dispute_id_value,
                "document_name": "eob.pdf",
                "mime_type": "application/pdf",
                "document_type": "OTHER",
                "metadata": {"document_intelligence_runs": [a09_result]},
            }]

    class VectorStore:
        def retrieve_all_dispute_chunks(self, *, organization_id, dispute_id):
            assert organization_id == str(organization_id_value)
            assert dispute_id == str(dispute_id_value)
            return [{
                "point_id": "chunk-1",
                "document_id": str(document_id_value),
                "organization_id": str(organization_id_value),
                "dispute_id": str(dispute_id_value),
                "page_number": 1,
                "chunk_index": 0,
                "content": "Paid amount 600.00",
            }]

        def close(self):
            pass

    dispute_id_value = str(dispute_id)
    organization_id_value = str(organization_id)
    document_id_value = str(document_id)
    service = EvidenceRetrievalService(
        repository=Repository(),
        vector_store=VectorStore(),
    )
    documents, chunks = service.retrieve_evidence(dispute_id, organization_id)

    assert documents[0].processing_status == DocumentProcessingStatus.PARTIAL
    assert documents[0].document_type == "EOB"
    assert documents[0].available_categories == [EvidenceCategory.PAYMENT]
    assert documents[0].extracted_metadata["entities"][0]["field_name"] == "qpa"
    assert chunks[0].document_id == str(document_id)
    assert chunks[0].chunk_id == "chunk-1"

    qpa_requirement = next(
        item
        for item in get_evidence_checklist(
            stage=EvidenceStage.INITIATION,
            include_optional=False,
        )
        if item.requirement_code == "IDR_INITIATION_QPA"
    )
    entity_matches = match_evidence(
        requirements=[qpa_requirement],
        documents=documents,
        chunks=[],
    )
    assert len(entity_matches) == 1
    assert entity_matches[0].requires_review is True
    assert entity_matches[0].source_reference.page_number == 1


def test_a10_matching_keeps_both_pages_of_conflicting_payment_evidence():
    requirement = next(
        item for item in get_evidence_checklist(stage=EvidenceStage.INITIATION)
        if item.requirement_code == "IDR_INITIATION_INITIAL_PAYMENT"
    )
    document = EvidenceDocumentInput(
        document_id=uuid4(), dispute_id=uuid4(), document_type="EOB",
        processing_status=DocumentProcessingStatus.PARTIAL,
        extracted_metadata={"entities": [
            {"field_name": "paid_amount", "extracted_value": "15.00", "page_number": 2},
            {"field_name": "paid_amount", "extracted_value": "25.00", "page_number": 5},
        ]},
    )
    matches = match_evidence(requirements=[requirement], documents=[document], chunks=[])

    assert [item.source_reference.page_number for item in matches] == [2, 5]
    assert all(item.conflict_detected and item.requires_review for item in matches)


def test_a10_human_review_resolves_candidate_and_recalculates_readiness(monkeypatch):
    dispute_id = uuid4()
    organization_id = uuid4()
    reviewer_id = uuid4()
    document_id = uuid4()
    requirement = next(
        item
        for item in get_evidence_checklist(
            stage=EvidenceStage.INITIATION,
            include_optional=False,
        )
        if item.requirement_code == "IDR_INITIATION_QPA"
    )
    source = EvidenceSourceReference(
        document_id=document_id,
        page_number=1,
        chunk_id="qpa-chunk-1",
        chunk_index=0,
        source_text="QPA listed for the disputed service.",
    )
    finding = EvidenceRequirementFinding(
        requirement_code=requirement.requirement_code,
        title=requirement.title,
        category=requirement.category,
        status=EvidenceRequirementStatus.REQUIRES_REVIEW,
        severity=EvidenceSeverity.CRITICAL,
        is_mandatory=True,
        blocks_readiness=True,
        explanation="Candidate needs reviewer confirmation.",
        matched_documents=[source],
    )
    response = EvidenceReadinessResponse(
        assessment_id=uuid4(),
        dispute_id=dispute_id,
        stage=EvidenceStage.INITIATION,
        readiness_status=EvidenceReadinessStatus.NOT_READY,
        total_requirements=1,
        satisfied_requirements=0,
        missing_requirements=0,
        incomplete_requirements=0,
        review_required_count=1,
        findings=[finding],
        evaluated_document_ids=[document_id],
        assessed_at=datetime.now(timezone.utc),
    )

    reviewed = EvidenceReadinessService.apply_human_review(
        response=response,
        decisions=[
            EvidenceRequirementReview(
                requirement_code=requirement.requirement_code,
                decision=EvidenceReviewDecisionStatus.SATISFIED,
                source_references=[
                    source.model_copy(update={"source_text": "client-edited text"})
                ],
                review_notes="Verified against the original page.",
            )
        ],
        reviewer_id=reviewer_id,
    )

    assert reviewed.readiness_status == EvidenceReadinessStatus.READY
    assert reviewed.satisfied_requirements == 1
    assert reviewed.review_required_count == 0
    assert reviewed.findings[0].automated_status == EvidenceRequirementStatus.REQUIRES_REVIEW
    assert reviewed.findings[0].reviewed_by == reviewer_id
    assert reviewed.findings[0].review_notes == "Verified against the original page."
    assert reviewed.findings[0].matched_documents[0].source_text == source.source_text

    class CapturingDb:
        def __init__(self):
            self.rows = []
            self.flushed = False

        def add(self, row):
            self.rows.append(row)

        def flush(self):
            self.flushed = True

    capturing_db = CapturingDb()
    persisted = EvidenceReviewRepository().add_reviewed_findings(
        capturing_db,
        response=reviewed,
        organization_id=organization_id,
    )
    assert capturing_db.flushed is True
    assert len(persisted) == 1
    assert persisted[0].reviewer_user_id == reviewer_id
    assert persisted[0].decision == "SATISFIED"
    assert persisted[0].automated_status == "REQUIRES_REVIEW"
    assert persisted[0].source_references == [{
        "document_id": str(document_id),
        "page_number": 1,
        "chunk_id": "qpa-chunk-1",
        "chunk_index": 0,
    }]

    class FakeAgent:
        def assess_dispute(self, *, request, organization_id):
            assert request.dispute_id == dispute_id
            assert organization_id == provider.organization_id
            return response

    provider = ProviderContext(organization_id=organization_id, user_id=reviewer_id)
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a10_evidence_readiness.router.require_active_dispute_party",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a10_evidence_readiness.router.EvidenceReadinessAgent",
        FakeAgent,
    )
    saved_reviews = []

    class FakeDb:
        committed = False

        def commit(self):
            self.committed = True

        def rollback(self):
            pass

    fake_db = FakeDb()

    class FakeReviewRepository:
        def add_reviewed_findings(self, db, *, response, organization_id):
            saved_reviews.extend(
                finding for finding in response.findings
                if finding.reviewed_by is not None
            )

        def find_by_assessment(self, db, *, assessment_id, organization_id):
            return [SimpleNamespace(
                review_id=uuid4(),
                assessment_id=assessment_id,
                organization_id=organization_id,
                dispute_id=dispute_id,
                reviewer_user_id=reviewer_id,
                stage="INITIATION",
                checklist_version="1.0",
                requirement_code=requirement.requirement_code,
                automated_status="REQUIRES_REVIEW",
                decision="SATISFIED",
                source_references=[{
                    "document_id": str(document_id),
                    "page_number": 1,
                    "chunk_id": "qpa-chunk-1",
                    "chunk_index": 0,
                }],
                review_notes="Verified against the original page.",
                reviewed_at=reviewed.findings[0].reviewed_at,
            )]

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a10_evidence_readiness.router.EvidenceReviewRepository",
        FakeReviewRepository,
    )
    app = FastAPI()
    app.include_router(readiness_router)
    app.dependency_overrides[get_provider_context] = lambda: provider
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)
    review_request = EvidenceReadinessReviewRequest(
        assessment_request=EvidenceReadinessRequest(
            dispute_id=dispute_id,
            stage=EvidenceStage.INITIATION,
        ),
        decisions=[
            EvidenceRequirementReview(
                requirement_code=requirement.requirement_code,
                decision=EvidenceReviewDecisionStatus.SATISFIED,
                source_references=[source],
                review_notes="Verified against the original page.",
            )
        ],
    )
    api_response = client.post(
        "/evidence-readiness/assess/review",
        json=review_request.model_dump(mode="json"),
    )
    assert api_response.status_code == 200
    assert api_response.json()["readiness_status"] == "READY"
    assert api_response.json()["findings"][0]["reviewed_by"] == str(reviewer_id)
    assert any("saved to the PostgreSQL review history" in item for item in api_response.json()["limitations"])
    assert fake_db.committed is True
    assert len(saved_reviews) == 1

    history_response = client.get(
        f"/evidence-readiness/assess/reviews/{api_response.json()['assessment_id']}"
    )
    assert history_response.status_code == 200
    assert history_response.json()["reviews"][0]["reviewer_user_id"] == str(reviewer_id)


def test_a10_human_review_rejects_unreturned_source_reference():
    finding = EvidenceRequirementFinding(
        requirement_code="REVIEW_ME",
        title="Review me",
        category=EvidenceCategory.QPA,
        status=EvidenceRequirementStatus.REQUIRES_REVIEW,
        blocks_readiness=True,
        explanation="Candidate.",
        matched_documents=[
            EvidenceSourceReference(
                document_id=uuid4(),
                page_number=1,
                chunk_id="real-source",
                chunk_index=0,
            )
        ],
    )
    response = EvidenceReadinessResponse(
        assessment_id=uuid4(),
        dispute_id=uuid4(),
        stage=EvidenceStage.INITIATION,
        readiness_status=EvidenceReadinessStatus.NOT_READY,
        total_requirements=1,
        satisfied_requirements=0,
        missing_requirements=0,
        incomplete_requirements=0,
        review_required_count=1,
        findings=[finding],
        assessed_at=datetime.now(timezone.utc),
    )

    with pytest.raises(ValueError, match="not returned by this assessment"):
        EvidenceReadinessService.apply_human_review(
            response=response,
            decisions=[
                EvidenceRequirementReview(
                    requirement_code="REVIEW_ME",
                    decision=EvidenceReviewDecisionStatus.SATISFIED,
                    source_references=[
                        EvidenceSourceReference(
                            document_id=uuid4(),
                            page_number=1,
                            chunk_id="invented-source",
                            chunk_index=0,
                        )
                    ],
                )
            ],
            reviewer_id=uuid4(),
        )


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

    import backend.app.modules.provider_preidr.agents.a10_evidence_readiness.agent as agent_mod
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
    provider = ProviderContext(organization_id=org_id, user_id=uuid4())
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a10_evidence_readiness.router.EvidenceReadinessAgent",
        lambda: EvidenceReadinessAgent(),
    )

    app = FastAPI()
    app.include_router(readiness_router)
    app.dependency_overrides[get_provider_context] = lambda: provider
    client = TestClient(app)

    res = client.post(f"/evidence-readiness/assess/claim/{claim_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["dispute_id"] == claim_id
    assert data["readiness_status"] == EvidenceReadinessStatus.INSUFFICIENT_DATA.value
    assert data["limitations"]


def test_a10_claim_scoped_retrieval_evaluates_processed_documents_and_chunks(monkeypatch):
    """Claim-scoped retrieval evaluates A09-processed documents and Qdrant chunks."""
    claim_id = uuid4()
    org_id = uuid4()
    doc_id = uuid4()

    class FakeClaimDocService:
        def list_claim_documents(self, *, organization_id, claim_id):
            return [
                {
                    "document_id": doc_id,
                    "organization_id": org_id,
                    "dispute_id": None,
                    "document_type": "CLINICAL_RECORD",
                    "document_name": "clinical_record.pdf",
                    "mime_type": "application/pdf",
                    "metadata": {
                        "claim_id": str(claim_id),
                        "document_intelligence_runs": [
                            {
                                "processing_status": "COMPLETED",
                                "classification": "CLINICAL_RECORD",
                                "extracted_entities": [
                                    {"field_name": "clinical_summary", "extracted_value": "Emergency stabilization."}
                                ],
                                "indexed_chunk_count": 1,
                            }
                        ],
                    },
                }
            ]

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_retrieval.VectorStore.retrieve_chunks_for_documents",
        lambda self, organization_id, document_ids, page_size=100: [
            {
                "point_id": "pt-1",
                "document_id": str(doc_id),
                "organization_id": str(org_id),
                "dispute_id": None,
                "page_number": 1,
                "chunk_index": 0,
                "content": "Emergency department clinical record and medical necessity summary.",
            }
        ],
    )

    agent = EvidenceReadinessAgent(document_service=FakeClaimDocService())
    res = agent.assess_claim(
        claim_id=claim_id,
        organization_id=org_id,
        stage=EvidenceStage.INITIATION,
    )

    assert res.total_requirements > 0
    assert res.evaluated_document_ids == [doc_id]
    assert res.findings
