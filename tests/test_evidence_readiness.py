from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceCategory,
    EvidenceChecklistRequirement,
    EvidenceDocumentInput,
    EvidenceReadinessRequest,
    EvidenceReadinessResponse,
    EvidenceRequirementStatus,
    EvidenceStage,
    EvidenceSourceReference,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_evaluator import (
    EvidenceMatch,
    evaluate_requirement,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_matcher import (
    RetrievedEvidenceChunk,
    match_evidence,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_retrieval import (
    EvidenceRetrievalService,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_service import (
    EvidenceReadinessService,
)
from backend.app.modules.provider_preidr.services.A10_evidence_readiness.evidence_checklist import (
    get_evidence_checklist,
)
from backend.app.modules.provider_preidr.agents.a10_evidence_readiness import router as evidence_router
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
)

ORG_ID = UUID("33333333-3333-4333-8333-333333333333")
OTHER_ORG_ID = UUID("44444444-4444-4444-8444-444444444444")
DISPUTE_ID = UUID("22222222-2222-4222-8222-222222222222")
OTHER_DISPUTE_ID = UUID("55555555-5555-4555-8555-555555555555")
DOC_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_DOC_ID = UUID("66666666-6666-4666-8666-666666666666")


class FakeRepository:
    def __init__(self, records):
        self.records = records
        self.calls = []

    def find_by_dispute_id(self, **kwargs):
        self.calls.append(kwargs)
        return self.records


class FakeVectorStore:
    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = []

    def retrieve_all_dispute_chunks(self, **kwargs):
        self.calls.append(kwargs)
        return self.chunks

    def close(self):
        pass


def document_row(document_id=DOC_ID, organization_id=ORG_ID, dispute_id=DISPUTE_ID):
    return {
        "document_id": document_id,
        "organization_id": organization_id,
        "dispute_id": dispute_id,
        "document_name": "evidence.pdf",
        "mime_type": "application/pdf",
        "document_type": "EOB",
        "created_at": datetime.now(timezone.utc),
    }


def chunk_row(document_id=DOC_ID, organization_id=ORG_ID, dispute_id=DISPUTE_ID):
    return {
        "point_id": "qdrant-point-1",
        "document_id": str(document_id),
        "organization_id": str(organization_id),
        "dispute_id": str(dispute_id),
        "page_number": 1,
        "chunk_index": 0,
        "content": "Claim number: 12345. Payment amount: $100.",
    }


def test_retrieval_enforces_database_and_qdrant_organization_dispute_scope():
    repository = FakeRepository([
        document_row(),
        document_row(OTHER_DOC_ID, OTHER_ORG_ID),
        document_row(OTHER_DOC_ID, ORG_ID, OTHER_DISPUTE_ID),
    ])
    vector_store = FakeVectorStore([
        chunk_row(),
        chunk_row(OTHER_DOC_ID, OTHER_ORG_ID),
        chunk_row(OTHER_DOC_ID, ORG_ID, OTHER_DISPUTE_ID),
        chunk_row(OTHER_DOC_ID),  # In-scope Qdrant point, absent from PostgreSQL.
    ])

    documents, chunks = EvidenceRetrievalService(
        repository, vector_store
    ).retrieve_evidence(DISPUTE_ID, ORG_ID)

    assert [document.document_id for document in documents] == [DOC_ID]
    assert [chunk.document_id for chunk in chunks] == [str(DOC_ID)]
    assert documents[0].processing_status == DocumentProcessingStatus.PROCESSED
    assert repository.calls == [{
        "dispute_id": str(DISPUTE_ID), "organization_id": str(ORG_ID)
    }]
    assert vector_store.calls == [{
        "organization_id": str(ORG_ID), "dispute_id": str(DISPUTE_ID)
    }]


def test_document_without_indexed_chunks_is_unknown_not_failed():
    documents, chunks = EvidenceRetrievalService(
        FakeRepository([document_row()]), FakeVectorStore([])
    ).retrieve_evidence(DISPUTE_ID, ORG_ID)

    assert chunks == []
    assert documents[0].processing_status == DocumentProcessingStatus.UNKNOWN


def test_keyword_match_is_only_a_candidate_and_remains_incomplete():
    requirement = EvidenceChecklistRequirement(
        requirement_code="OPEN_NEGOTIATION_CLAIM_NUMBERS",
        title="Claim numbers",
        description="The notice must identify claim numbers.",
        category=EvidenceCategory.CLAIM,
        stage=EvidenceStage.INITIATION,
        is_mandatory=True,
        blocks_readiness=True,
    )
    document = EvidenceDocumentInput(
        document_id=DOC_ID,
        dispute_id=DISPUTE_ID,
        processing_status=DocumentProcessingStatus.PROCESSED,
    )
    chunk = RetrievedEvidenceChunk(
        document_id=str(DOC_ID), page_number=1,
        chunk_id="qdrant-point-1", chunk_index=0,
        text="Claim number: 12345",
    )
    matches = match_evidence(
        requirements=[requirement], documents=[document], chunks=[chunk]
    )
    finding = evaluate_requirement(requirement, matches)

    assert len(matches) == 1
    assert finding.status == EvidenceRequirementStatus.INCOMPLETE
    assert finding.matched_documents[0].document_id == DOC_ID
    assert finding.matched_documents[0].page_number == 1
    assert finding.matched_documents[0].chunk_id == "qdrant-point-1"


def test_evaluator_supports_satisfied_and_requires_review_states():
    requirement = EvidenceChecklistRequirement(
        requirement_code="PAYMENT_NOTICE", title="Payment notice",
        description="Payment evidence", category=EvidenceCategory.PAYMENT,
        stage=EvidenceStage.INITIATION, is_mandatory=True,
        blocks_readiness=True,
    )
    source = EvidenceSourceReference(
        document_id=DOC_ID, page_number=1,
        chunk_id="qdrant-point-1", chunk_index=0,
        source_text="Payment amount: $100",
    )
    complete = EvidenceMatch(
        requirement_code="PAYMENT_NOTICE", source_reference=source,
        evidence_text="Payment amount: $100", is_relevant=True,
        is_complete=True,
    )
    conflicting = EvidenceMatch(
        requirement_code="PAYMENT_NOTICE", source_reference=source,
        evidence_text="Conflicting payment amounts", is_relevant=True,
        conflict_detected=True,
    )

    assert evaluate_requirement(requirement, [complete]).status == (
        EvidenceRequirementStatus.SATISFIED
    )
    assert evaluate_requirement(requirement, [conflicting]).status == (
        EvidenceRequirementStatus.REQUIRES_REVIEW
    )


def test_assessment_without_usable_chunks_is_insufficient_data():
    result = EvidenceReadinessService().assess(
        request=EvidenceReadinessRequest(dispute_id=DISPUTE_ID),
        documents=[EvidenceDocumentInput(
            document_id=DOC_ID, dispute_id=DISPUTE_ID,
            processing_status=DocumentProcessingStatus.UNKNOWN,
        )],
        chunks=[],
    )

    assert result.readiness_status.value == "INSUFFICIENT_DATA"
    assert result.document_processing_findings[0].processing_status == (
        DocumentProcessingStatus.UNKNOWN
    )


def test_all_supported_stages_have_versioned_checklists():
    for stage in EvidenceStage:
        requirements = get_evidence_checklist(
            stage=stage,
            include_optional=False,
        )
        assert requirements
        assert all(item.stage != EvidenceStage.GENERAL for item in requirements)
        assert {item.checklist_version for item in requirements} == {"1.0"}


def test_assess_route_uses_authenticated_organization_context(monkeypatch):
    captured = {}

    class FakeAssessmentService:
        def assess_dispute(self, *, request, organization_id):
            captured["organization_id"] = organization_id
            return EvidenceReadinessResponse(
                assessment_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
                dispute_id=request.dispute_id,
                stage=request.stage,
                dispute_type=request.dispute_type,
                readiness_status="INSUFFICIENT_DATA",
                total_requirements=0,
                satisfied_requirements=0,
                missing_requirements=0,
                incomplete_requirements=0,
                review_required_count=0,
                findings=[],
                document_processing_findings=[],
                evaluated_document_ids=[],
                checklist_version="1.0",
                assessed_at=datetime.now(timezone.utc),
                limitations=["No test evidence was supplied."],
            )

    monkeypatch.setattr(
        evidence_router,
        "EvidenceReadinessService",
        FakeAssessmentService,
    )
    monkeypatch.setattr(
        evidence_router,
        "require_active_dispute_party",
        lambda **kwargs: None,
    )
    app = FastAPI()
    app.include_router(evidence_router.router, prefix="/api/v1/provider-preidr")
    app.dependency_overrides[get_provider_context] = lambda: ProviderContext(
        organization_id=ORG_ID,
        user_id=uuid4(),
    )

    response = TestClient(app).post(
        "/api/v1/provider-preidr/evidence-readiness/assess",
        json={"dispute_id": str(DISPUTE_ID), "stage": "GENERAL"},
    )

    assert response.status_code == 200
    assert captured["organization_id"] == ORG_ID
    assert response.json()["readiness_status"] == "INSUFFICIENT_DATA"


def test_assess_route_does_not_fall_back_to_development_identity(monkeypatch):
    monkeypatch.setenv("DEV_PROVIDER_ORGANIZATION_ID", str(ORG_ID))
    app = FastAPI()
    app.include_router(evidence_router.router, prefix="/api/v1/provider-preidr")
    response = TestClient(app).post(
        "/api/v1/provider-preidr/evidence-readiness/assess",
        json={"dispute_id": str(DISPUTE_ID), "stage": "GENERAL"},
    )
    assert response.status_code == 401
