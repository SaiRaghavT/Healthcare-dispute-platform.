"""Unit tests for Agent A08: Document Intake.

Verifies file validation, SHA-256 hashing, storage, canonical claim association,
duplicate detection, LangGraph node execution, and API routing.
"""

from __future__ import annotations

import io
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a08_document_intake.agent import (
    DocumentIntakeAgent,
    a08_intake_node,
    run_a08_document_intake,
)
from backend.app.modules.provider_preidr.agents.a08_document_intake.router import router as doc_router
from backend.app.modules.provider_preidr.agents.a08_document_intake.schemas import (
    A08DocumentRecord,
    DocumentCategory,
)


class FakeDocumentService:
    """In-memory mock for DocumentService."""

    def __init__(self):
        self.documents: dict[str, dict] = {}
        self.claim_docs: dict[str, list[dict]] = {}

    def upload_document(
        self,
        organization_id: str,
        document_type: str,
        filename: str,
        file_bytes: bytes,
        uploaded_by: str | None = None,
        dispute_id: str | None = None,
        claim_id: str | None = None,
        metadata: dict | None = None,
    ) -> dict:
        import hashlib
        checksum = hashlib.sha256(file_bytes).hexdigest()

        # Check duplicate
        for doc in self.documents.values():
            if doc["organization_id"] == organization_id and doc["content_sha256"] == checksum:
                return {
                    "message": "Document already exists",
                    "document_id": str(doc["document_id"]),
                    "duplicate": True,
                    "checksum": checksum,
                    "storage_uri": doc["storage_uri"],
                    "dispute_id": dispute_id,
                    "claim_id": claim_id,
                }

        doc_id = str(uuid4())
        record = {
            "document_id": doc_id,
            "organization_id": organization_id,
            "dispute_id": dispute_id,
            "document_type": document_type,
            "document_name": filename,
            "mime_type": "application/pdf" if filename.endswith(".pdf") else "text/plain",
            "storage_uri": f"mock_storage/{doc_id}",
            "content_sha256": checksum,
            "uploaded_by": uploaded_by,
            "created_at": None,
            "metadata": metadata or {},
        }
        self.documents[doc_id] = record
        if claim_id:
            self.claim_docs.setdefault(str(claim_id), []).append(record)

        return {
            "message": "Document uploaded successfully",
            "document_id": doc_id,
            "duplicate": False,
            "checksum": checksum,
            "storage_uri": record["storage_uri"],
            "dispute_id": dispute_id,
            "claim_id": claim_id,
            "validation": {"mime_type": record["mime_type"], "extension": ".pdf"},
        }

    def list_claim_documents(self, claim_id: str, organization_id: str) -> list[dict]:
        return [
            d for d in self.claim_docs.get(str(claim_id), [])
            if d["organization_id"] == organization_id
        ]

    def get_document(self, document_id: str, organization_id: str) -> dict | None:
        doc = self.documents.get(str(document_id))
        if doc and doc["organization_id"] == organization_id:
            return doc
        return None


def test_a08_ingest_single_document_with_claim_id():
    fake_service = FakeDocumentService()
    agent = DocumentIntakeAgent(service=fake_service)

    org_id = uuid4()
    claim_id = uuid4()
    pdf_bytes = b"%PDF-1.4 mock clinical notes"

    record = agent.ingest_document(
        organization_id=org_id,
        claim_id=claim_id,
        filename="clinical_chart.pdf",
        file_bytes=pdf_bytes,
        document_category=DocumentCategory.CLINICAL_RECORD,
    )

    assert isinstance(record, A08DocumentRecord)
    assert record.claim_id == claim_id
    assert record.organization_id == org_id
    assert record.document_name == "clinical_chart.pdf"
    assert record.document_type == "CLINICAL_RECORD"
    assert record.is_duplicate is False
    assert len(record.content_sha256) == 64


def test_a08_duplicate_detection_returns_existing_document():
    fake_service = FakeDocumentService()
    agent = DocumentIntakeAgent(service=fake_service)

    org_id = uuid4()
    claim_id = uuid4()
    pdf_bytes = b"%PDF-1.4 identical document bytes"

    first = agent.ingest_document(
        organization_id=org_id,
        claim_id=claim_id,
        filename="first_upload.pdf",
        file_bytes=pdf_bytes,
    )
    second = agent.ingest_document(
        organization_id=org_id,
        claim_id=claim_id,
        filename="second_upload.pdf",
        file_bytes=pdf_bytes,
    )

    assert first.document_id == second.document_id
    assert second.is_duplicate is True


def test_a08_get_claim_documents_lists_associated_records():
    fake_service = FakeDocumentService()
    agent = DocumentIntakeAgent(service=fake_service)

    org_id = uuid4()
    claim_id = uuid4()

    agent.ingest_document(
        organization_id=org_id,
        claim_id=claim_id,
        filename="doc1.pdf",
        file_bytes=b"doc1 bytes",
        document_category=DocumentCategory.CLINICAL_RECORD,
    )
    agent.ingest_document(
        organization_id=org_id,
        claim_id=claim_id,
        filename="doc2.pdf",
        file_bytes=b"doc2 bytes",
        document_category=DocumentCategory.EOB_REMITTANCE,
    )

    output = agent.get_claim_documents(claim_id=claim_id, organization_id=org_id)
    assert output.claim_id == claim_id
    assert output.total_count == 2
    assert {d.document_type for d in output.documents} == {"CLINICAL_RECORD", "EOB_REMITTANCE"}


def test_a08_intake_node_mutates_state():
    fake_service = FakeDocumentService()
    org_id = str(uuid4())
    claim_id = str(uuid4())

    state = {
        "claim_id": claim_id,
        "organization_id": org_id,
        "pending_documents": [
            {
                "filename": "chart.pdf",
                "file_bytes": b"%PDF-1.4 chart bytes",
                "document_category": DocumentCategory.CLINICAL_RECORD,
                "notes": "Emergency physician note",
            }
        ],
    }

    updated = a08_intake_node(state, service=fake_service)
    assert updated["a08_status"] == "COMPLETED"
    assert len(updated["a08_documents"]) == 1
    assert updated["a08_documents"][0]["document_name"] == "chart.pdf"


def test_a08_router_claim_endpoints(monkeypatch):
    fake_service = FakeDocumentService()
    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a08_document_intake.router.DocumentIntakeAgent",
        lambda: DocumentIntakeAgent(service=fake_service),
    )

    app = FastAPI()
    app.include_router(doc_router)
    client = TestClient(app)

    claim_id = str(uuid4())
    file_content = b"%PDF-1.4 test router upload"

    response = client.post(
        f"/documents/claim/{claim_id}",
        files={"file": ("test.pdf", io.BytesIO(file_content), "application/pdf")},
        data={"document_type": "CLINICAL_RECORD"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["claim_id"] == claim_id
    assert data["document_name"] == "test.pdf"

    # Fetch list
    get_res = client.get(f"/documents/claim/{claim_id}")
    assert get_res.status_code == 200
    list_data = get_res.json()
    assert list_data["total_count"] == 1
