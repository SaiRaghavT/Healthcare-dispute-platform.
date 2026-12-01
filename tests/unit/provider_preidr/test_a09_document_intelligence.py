"""Unit tests for Agent A09: Document Intelligence.

Verifies document text extraction, classification, entity extraction,
citation provenance, multi-document claim processing, LangGraph node execution,
and API routing.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from backend.app.modules.provider_preidr.agents.a09_document_intelligence.agent import (
    DocumentIntelligenceAgent,
    a09_intelligence_node,
    run_a09_document_intelligence,
)
from backend.app.modules.provider_preidr.agents.a09_document_intelligence.router import (
    router as intel_router,
)
from backend.app.modules.provider_preidr.agents.a09_document_intelligence.schemas import (
    ClaimDocumentIntelligenceOutput,
    DocumentIntelligenceResult,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
)


class FakeDocService:
    def __init__(self, docs: list[dict]):
        self.docs = {d["document_id"]: d for d in docs}
        self.processing_results: dict[str, list[dict]] = {}

    def get_document(self, document_id: str, organization_id: str) -> dict | None:
        return self.docs.get(document_id)

    def list_claim_documents(self, claim_id: str, organization_id: str) -> list[dict]:
        return [
            d for d in self.docs.values()
            if d.get("metadata", {}).get("claim_id") == str(claim_id)
        ]

    def record_document_intelligence_result(
        self, document_id: str, organization_id: str, result: dict
    ) -> None:
        self.processing_results.setdefault(document_id, []).append(result)


class FakeIntelService:
    def __init__(self):
        self.extractions: dict[str, list[Document]] = {}

    def retrieve_and_extract(self, document_id: str, organization_id: str) -> list[Document]:
        return self.extractions.get(
            document_id,
            [
                Document(
                    page_content="Explanation of Benefits\nClaim #9988\nBilled: $1,500.00\nAllowed: $800.00\nPaid: $600.00\nCARC: CO-45",
                    metadata={"document_id": document_id, "page_number": 1, "source": "eob.pdf", "format": "application/pdf"},
                )
            ],
        )

    def classify_document(self, extracted_docs: list) -> dict:
        text = "\n".join(d.page_content for d in extracted_docs)
        if "Explanation of Benefits" in text or "EOB" in text:
            return {"document_type": "EOB", "confidence": 0.98}
        return {"document_type": "CLINICAL_RECORD", "confidence": 0.85}

    def extract_metadata(self, extracted_docs: list, document_type: str) -> dict:
        return {
            "metadata": {
                "claim_number": "9988",
                "billed_amount": "1500.00",
                "allowed_amount": "800.00",
                "paid_amount": "600.00",
                "carc_code": "CO-45",
            }
        }

    def validate_financial_data(self, metadata_result: dict) -> dict:
        return {
            "is_valid": True,
            "discrepancies": [],
        }

    def chunk_document(self, extracted_docs: list) -> list:
        return extracted_docs

    def index_document(self, chunks: list, organization_id: str, dispute_id: str | None = None) -> int:
        return len(chunks)


def test_a09_process_eob_document():
    doc_id = str(uuid4())
    org_id = uuid4()
    claim_id = uuid4()

    fake_doc_svc = FakeDocService([
        {
            "document_id": doc_id,
            "organization_id": str(org_id),
            "document_name": "payer_eob.pdf",
            "mime_type": "application/pdf",
            "storage_uri": f"storage/{doc_id}.pdf",
            "content_sha256": "abcdef123456" * 5 + "1234",
            "metadata": {"claim_id": str(claim_id)},
        }
    ])
    fake_intel_svc = FakeIntelService()

    agent = DocumentIntelligenceAgent(
        intelligence_service=fake_intel_svc,
        document_service=fake_doc_svc,
    )

    result = agent.process_document(
        document_id=UUID(doc_id),
        organization_id=org_id,
        claim_id=claim_id,
    )

    assert isinstance(result, DocumentIntelligenceResult)
    assert result.document_id == UUID(doc_id)
    assert result.claim_id == claim_id
    assert result.classification == "EOB"
    assert result.classification_confidence >= Decimal("0.9")
    assert result.financial_validation is not None
    assert result.financial_validation["is_valid"] is True
    assert result.processing_status == "COMPLETED"
    assert fake_doc_svc.processing_results[doc_id][-1]["classification"] == "EOB"
    # Entities extracted from EOB
    field_names = {e.field_name for e in result.extracted_entities}
    assert "billed_amount" in field_names
    assert "carc_code" in field_names


def test_a09_preserves_actual_eob_pages_and_flags_conflicting_values(monkeypatch):
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.metadata_extractor import MetadataExtractor

    document_id, organization_id = uuid4(), uuid4()
    doc_service = FakeDocService([{"document_id": str(document_id)}])
    intel_service = FakeIntelService()
    intel_service.extractions[str(document_id)] = [
        Document(page_content="Explanation of Benefits\nPaid Amount: $15.00", metadata={"page_number": 2}),
        Document(page_content="Paid Amount: $25.00", metadata={"page_number": 5}),
    ]
    monkeypatch.setattr(intel_service, "extract_metadata", lambda pages, kind: MetadataExtractor().extract_eob_metadata(
        "\n".join(page.page_content for page in pages)
    ))
    agent = DocumentIntelligenceAgent(intelligence_service=intel_service, document_service=doc_service)
    monkeypatch.setattr(agent.llm_service, "is_available", lambda: False)
    result = agent.process_document(document_id=document_id, organization_id=organization_id)

    assert [(entity.page_number, entity.extracted_value) for entity in result.extracted_entities] == [
        (2, "15.00"), (5, "25.00"),
    ]
    assert result.financial_validation is None
    assert result.processing_status == "PARTIAL"
    assert "CONFLICTING_EOB_FIELDS_REVIEW_REQUIRED" in result.processing_warnings


def test_a09_persists_failed_extraction_status():
    document_id = uuid4()
    organization_id = uuid4()
    fake_doc_service = FakeDocService([
        {
            "document_id": str(document_id),
            "organization_id": str(organization_id),
            "document_name": "broken.pdf",
        }
    ])

    class FailingIntelligenceService(FakeIntelService):
        def retrieve_and_extract(self, document_id: str, organization_id: str):
            raise ValueError("mocked extraction failure")

    agent = DocumentIntelligenceAgent(
        intelligence_service=FailingIntelligenceService(),
        document_service=fake_doc_service,
    )

    with pytest.raises(RuntimeError, match="Document extraction failed"):
        agent.process_document(
            document_id=document_id,
            organization_id=organization_id,
        )

    assert fake_doc_service.processing_results[str(document_id)][-1][
        "processing_status"
    ] == "FAILED"


def test_a09_process_claim_documents_aggregates_results():
    org_id = uuid4()
    claim_id = uuid4()
    doc1_id = str(uuid4())
    doc2_id = str(uuid4())

    fake_doc_svc = FakeDocService([
        {
            "document_id": doc1_id,
            "organization_id": str(org_id),
            "document_name": "eob.pdf",
            "mime_type": "application/pdf",
            "metadata": {"claim_id": str(claim_id)},
        },
        {
            "document_id": doc2_id,
            "organization_id": str(org_id),
            "document_name": "chart.pdf",
            "mime_type": "application/pdf",
            "metadata": {"claim_id": str(claim_id)},
        },
    ])
    fake_intel_svc = FakeIntelService()
    fake_intel_svc.extractions[doc2_id] = [
        Document(
            page_content="Clinical Notes: Patient admitted via Emergency Room.",
            metadata={"document_id": doc2_id, "page_number": 1, "source": "chart.pdf", "format": "application/pdf"},
        )
    ]

    agent = DocumentIntelligenceAgent(
        intelligence_service=fake_intel_svc,
        document_service=fake_doc_svc,
    )

    output = agent.process_claim_documents(claim_id=claim_id, organization_id=org_id)
    assert isinstance(output, ClaimDocumentIntelligenceOutput)
    assert output.claim_id == claim_id
    assert output.total_documents_processed == 2
    assert output.status == "COMPLETED"


def test_a09_intelligence_node_mutates_state():
    org_id = str(uuid4())
    claim_id = str(uuid4())
    doc_id = str(uuid4())

    fake_doc_svc = FakeDocService([
        {
            "document_id": doc_id,
            "organization_id": org_id,
            "document_name": "eob.pdf",
            "metadata": {"claim_id": claim_id},
        }
    ])
    fake_intel_svc = FakeIntelService()

    state = {
        "claim_id": claim_id,
        "organization_id": org_id,
        "a08_documents": [{"document_id": doc_id}],
    }

    # Pass agent with mocked services
    agent = DocumentIntelligenceAgent(
        intelligence_service=fake_intel_svc,
        document_service=fake_doc_svc,
    )
    # Monkeypatch DocumentIntelligenceAgent in the node
    import backend.app.modules.provider_preidr.agents.a09_document_intelligence.agent as agent_mod
    orig_agent = agent_mod.DocumentIntelligenceAgent
    agent_mod.DocumentIntelligenceAgent = lambda: agent
    try:
        updated = a09_intelligence_node(state)
        assert updated["a09_status"] == "COMPLETED"
        assert len(updated["a09_intelligence"]) == 1
        assert updated["a09_intelligence"][0]["classification"] == "EOB"
    finally:
        agent_mod.DocumentIntelligenceAgent = orig_agent


def test_a09_router_endpoints(monkeypatch):
    doc_id = str(uuid4())
    claim_id = str(uuid4())
    org_id = uuid4()

    fake_doc_svc = FakeDocService([
        {
            "document_id": doc_id,
            "organization_id": str(org_id),
            "document_name": "eob.pdf",
            "metadata": {"claim_id": claim_id},
        }
    ])
    fake_intel_svc = FakeIntelService()
    agent = DocumentIntelligenceAgent(
        intelligence_service=fake_intel_svc,
        document_service=fake_doc_svc,
    )

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a09_document_intelligence.router.DocumentIntelligenceAgent",
        lambda: agent,
    )
    app = FastAPI()
    app.include_router(intel_router)
    app.dependency_overrides[get_provider_context] = lambda: ProviderContext(
        organization_id=org_id,
        user_id=uuid4(),
    )
    client = TestClient(app)

    # Process document
    res = client.post(f"/document-intelligence/process/{doc_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["result"]["document_id"] == doc_id

    # Process claim
    res_claim = client.post(f"/document-intelligence/claim/{claim_id}")
    assert res_claim.status_code == 200
    claim_data = res_claim.json()
    assert claim_data["claim_id"] == claim_id
    assert claim_data["total_documents_processed"] == 1


def test_a09_with_llm_semantic_extraction():
    """Verify that Agent A09 invokes LLM for medical necessity, acuity, and clinical semantics."""
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.llm_extractor import (
        LLMDocumentIntelligenceService,
    )

    doc_id = uuid4()
    org_id = uuid4()
    claim_id = uuid4()

    fake_doc_svc = FakeDocService([
        {
            "document_id": str(doc_id),
            "organization_id": str(org_id),
            "document_name": "operative_report.pdf",
            "metadata": {"claim_id": str(claim_id)},
        }
    ])

    fake_intel_svc = FakeIntelService()
    fake_intel_svc.extractions[str(doc_id)] = [
        Document(
            page_content="Emergency Department Physician Charting. Patient presented with acute chest pain and hypoxia.",
            metadata={"document_id": str(doc_id), "page_number": 1, "source": "operative_report.pdf"},
        )
    ]

    mock_llm_response = '''{
      "document_type": "CLINICAL_RECORD",
      "confidence": 0.98,
      "classification_rationale": "Physician notes for emergency medical treatment.",
      "clinical_summary": "Emergency resuscitation and stabilization for acute hypoxia.",
      "medical_necessity_rationale": "Direct airway intervention was mandatory to prevent respiratory collapse.",
      "patient_acuity": "Emergency",
      "denial_reasons": ["Payer downcoded without reviewing airway charts."],
      "carc_codes": ["45"],
      "rarc_codes": ["N56"],
      "financial_amounts": {"billed": "12500.00", "allowed": "1800.00"}
    }'''

    mock_llm_service = LLMDocumentIntelligenceService(
        llm_caller=lambda prompt: mock_llm_response
    )

    agent = DocumentIntelligenceAgent(
        intelligence_service=fake_intel_svc,
        document_service=fake_doc_svc,
        llm_service=mock_llm_service,
    )

    result = agent.process_document(
        document_id=doc_id,
        organization_id=org_id,
        claim_id=claim_id,
    )

    assert result.classification == "CLINICAL_RECORD"
    assert result.classification_confidence >= Decimal("0.9")

    # Check extracted LLM entities
    fields = {e.field_name: e.extracted_value for e in result.extracted_entities}
    assert "medical_necessity" in fields
    assert "airway intervention" in fields["medical_necessity"]
    assert fields.get("patient_acuity") == "Emergency"
    assert fields.get("carc") == "45"
    assert fields.get("rarc") == "N56"


def test_classifier_recognizes_era_remittance_advice_documents():
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier import (
        DocumentClassifier,
    )

    classifier = DocumentClassifier()
    docs = [
        Document(
            page_content=(
                "Payer Remittance Advice\n"
                "Claim-level service adjudication\n"
                "Payer control PCLM-12345\n"
                "Billed $685.00 Allowed $548.00 Paid $438.40"
            ),
            metadata={"page": 1},
        )
    ]
    result = classifier.classify(docs)
    assert result["document_type"] == "ERA"
    assert result["confidence"] >= 0.75
    assert result["requires_review"] is False


def test_classifier_keeps_ordinary_contract_distinct_from_eob_and_era():
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier import (
        DocumentClassifier,
    )

    classifier = DocumentClassifier()
    docs = [
        Document(
            page_content=(
                "Participating Provider Agreement and Fee Schedule.\n"
                "Reimbursement rate is 110% of Medicare.\n"
                "Contract effective date: 2026-01-01."
            ),
            metadata={"page": 1},
        )
    ]
    result = classifier.classify(docs)
    assert result["document_type"] == "CONTRACT"
    assert result["document_type"] not in {"EOB", "ERA"}
    assert result["requires_review"] is False


def test_classifier_flags_low_confidence_or_ambiguous_documents():
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier import (
        DocumentClassifier,
    )

    classifier = DocumentClassifier()
    # Low-confidence single match
    low_conf = classifier.classify([Document(page_content="Fee schedule addendum only.", metadata={"page": 1})])
    assert low_conf["confidence"] < 0.5
    assert low_conf["requires_review"] is True

    # Ambiguous tie between CONTRACT (1) and CLAIM_FORM (1)
    ambiguous = classifier.classify([Document(page_content="Fee schedule with place of service details.", metadata={"page": 1})])
    assert ambiguous["document_type"] == "OTHER"
    assert ambiguous["confidence"] == 0.0
    assert ambiguous["requires_review"] is True

    # Unknown content
    unknown = classifier.classify([Document(page_content="Unstructured scanned memo with no taxonomy terms.", metadata={"page": 1})])
    assert unknown["document_type"] == "OTHER"
    assert unknown["requires_review"] is True


def test_metadata_extraction_runs_only_for_valid_eob_or_era_classification():
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_intelligence_service import (
        DocumentIntelligenceService,
    )

    service = DocumentIntelligenceService()
    docs = [
        Document(
            page_content="Payer Remittance Advice\nClaim Number: MHC5-CLM-100\nBilled Amount: $500.00\nAllowed Amount: $400.00\nPaid Amount: $320.00\nPatient Responsibility: $80.00",
            metadata={"page": 1},
        )
    ]
    era_meta = service.extract_metadata(docs, "ERA")
    assert era_meta["document_type"] == "EOB"
    assert era_meta["metadata"]["claim_number"] == "MHC5-CLM-100"
    assert era_meta["metadata"]["paid_amount"] == Decimal("320.00")

    with pytest.raises(ValueError, match="not yet supported"):
        service.extract_metadata(docs, "CONTRACT")

    with pytest.raises(ValueError, match="not yet supported"):
        service.extract_metadata(docs, "OTHER")


