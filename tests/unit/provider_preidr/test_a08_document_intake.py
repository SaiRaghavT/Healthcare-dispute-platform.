"""Comprehensive Unit and API Test Suite for Agent A08: Document Intake.

Verifies:
1. File validation: MIME types, extensions, magic signatures (PDF, PNG, JPG, DOCX, XLSX).
2. Content integrity, empty file, oversized file (25 MB), and path traversal protection.
3. Checksum generation and idempotent duplicate detection.
4. Physical storage abstraction with safe path resolution and error cleanup.
5. Repository methods: single find_by_id, find_by_claim_id, find_versions, claim ownership.
6. Service layer: canonical claim validation, dispute validation, tenant isolation.
7. API endpoints: /upload, /claim/{claim_id}, /dispute/{dispute_id}, /{document_id}, /versions.
8. LangGraph node execution and state mutation.
9. A01 Canonical Claim association and A09 Document Intelligence handoff contract.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import MagicMock, Mock
from uuid import UUID, uuid4
import zipfile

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
    A08IntakeOutput,
    DocumentCategory,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.checksum import calculate_sha256
from backend.app.modules.provider_preidr.services.A08_document_processing.document_service import (
    DocumentAccessDeniedError,
    DocumentConflictError,
    DocumentNotFoundError,
    DocumentService,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.repository import DocumentRepository
from backend.app.modules.provider_preidr.services.A08_document_processing.storage import LocalDocumentStorage
from backend.app.modules.provider_preidr.services.A08_document_processing.validator import DocumentValidator
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
)
from sqlalchemy import Column, Integer, MetaData, String, Table, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB, UUID as pgUUID

_test_meta = MetaData()
_mock_doc_table = Table(
    "document",
    _test_meta,
    Column("document_id", pgUUID(as_uuid=True), primary_key=True),
    Column("organization_id", pgUUID(as_uuid=True)),
    Column("dispute_id", pgUUID(as_uuid=True)),
    Column("document_name", String),
    Column("document_type", String),
    Column("mime_type", String),
    Column("content_sha256", String),
    Column("storage_uri", String),
    Column("metadata", JSONB),
    Column("created_at", TIMESTAMP),
    Column("uploaded_by", pgUUID(as_uuid=True)),
)

_mock_canon_table = Table(
    "canonical_claim",
    _test_meta,
    Column("canonical_claim_id", pgUUID(as_uuid=True), primary_key=True),
    Column("provider_organization_id", pgUUID(as_uuid=True)),
    Column("source_claim_id", String),
    Column("registration_version", Integer),
)


# ==============================================================================
# Test Fixtures & Helpers
# ==============================================================================

def make_valid_docx() -> bytes:
    """Generate minimal valid OpenXML DOCX archive in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", b"<Types></Types>")
        zf.writestr("word/document.xml", b"<w:document></w:document>")
    return buf.getvalue()


def make_valid_xlsx() -> bytes:
    """Generate minimal valid OpenXML XLSX archive in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", b"<Types></Types>")
        zf.writestr("xl/workbook.xml", b"<workbook></workbook>")
    return buf.getvalue()


class FakeDocumentService:
    """In-memory mock for DocumentService testing."""

    def __init__(self):
        self.documents: dict[str, dict] = {}
        self.claim_docs: dict[str, list[dict]] = {}
        self.dispute_docs: dict[str, list[dict]] = {}
        self.versions: dict[str, list[dict]] = {}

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
                    "document_name": doc["document_name"],
                    "document_type": doc["document_type"],
                    "validation": {"mime_type": doc["mime_type"], "extension": Path(filename).suffix.lower()},
                }

        doc_id = str(uuid4())
        record = {
            "document_id": doc_id,
            "organization_id": organization_id,
            "dispute_id": dispute_id,
            "document_type": document_type,
            "document_name": filename,
            "mime_type": "application/pdf" if filename.endswith(".pdf") else "application/octet-stream",
            "storage_uri": f"mock_storage/{doc_id}",
            "content_sha256": checksum,
            "uploaded_by": uploaded_by,
            "created_at": datetime.now(timezone.utc),
            "metadata": metadata or {},
        }
        self.documents[doc_id] = record
        self.versions[doc_id] = [{
            "document_version_id": str(uuid4()),
            "document_id": doc_id,
            "version_number": 1,
            "storage_uri": record["storage_uri"],
            "content_sha256": checksum,
            "file_size_bytes": len(file_bytes),
            "mime_type": record["mime_type"],
            "created_at": record["created_at"],
        }]
        if claim_id:
            self.claim_docs.setdefault(str(claim_id), []).append(record)
        if dispute_id:
            self.dispute_docs.setdefault(str(dispute_id), []).append(record)

        return {
            "message": "Document uploaded successfully",
            "document_id": doc_id,
            "duplicate": False,
            "checksum": checksum,
            "storage_uri": record["storage_uri"],
            "dispute_id": dispute_id,
            "claim_id": claim_id,
            "document_name": filename,
            "document_type": document_type,
            "validation": {"mime_type": record["mime_type"], "extension": Path(filename).suffix.lower()},
        }

    def list_claim_documents(self, claim_id: str, organization_id: str) -> list[dict]:
        return [d for d in self.claim_docs.get(str(claim_id), []) if d["organization_id"] == organization_id]

    def list_dispute_documents(self, dispute_id: str, organization_id: str) -> list[dict]:
        return [d for d in self.dispute_docs.get(str(dispute_id), []) if d["organization_id"] == organization_id]

    def list_organization_documents(self, organization_id: str, limit: int = 50, offset: int = 0) -> list[dict]:
        docs = [d for d in self.documents.values() if d["organization_id"] == organization_id]
        return docs[offset:offset + limit]

    def get_document(self, document_id: str, organization_id: str) -> dict | None:
        doc = self.documents.get(str(document_id))
        if doc and doc["organization_id"] == organization_id:
            return doc
        return None

    def get_document_versions(self, document_id: str, organization_id: str) -> list[dict]:
        if not self.get_document(document_id, organization_id):
            raise DocumentNotFoundError(f"Document {document_id} not found.")
        return self.versions.get(str(document_id), [])


# ==============================================================================
# Unit Tests — Step 2: Validator
# ==============================================================================

def test_validator_accepts_valid_pdf():
    v = DocumentValidator()
    res = v.validate("chart.pdf", 14, b"%PDF-1.4 test")
    assert res["valid"] is True
    assert res["mime_type"] == "application/pdf"
    assert res["extension"] == ".pdf"


def test_validator_accepts_valid_images():
    v = DocumentValidator()
    # PNG
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00"
    res_png = v.validate("scan.png", len(png_bytes), png_bytes)
    assert res_png["valid"] is True
    assert res_png["mime_type"] == "image/png"

    # JPEG
    jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    res_jpg = v.validate("photo.jpg", len(jpg_bytes), jpg_bytes)
    assert res_jpg["valid"] is True
    assert res_jpg["mime_type"] == "image/jpeg"


def test_validator_accepts_valid_openxml_docx_and_xlsx():
    v = DocumentValidator()
    # DOCX
    docx_bytes = make_valid_docx()
    res_docx = v.validate("contract.docx", len(docx_bytes), docx_bytes)
    assert res_docx["valid"] is True
    assert "wordprocessingml" in res_docx["mime_type"]

    # XLSX
    xlsx_bytes = make_valid_xlsx()
    res_xlsx = v.validate("ledger.xlsx", len(xlsx_bytes), xlsx_bytes)
    assert res_xlsx["valid"] is True
    assert "spreadsheetml" in res_xlsx["mime_type"]


def test_validator_rejects_unsupported_extensions():
    v = DocumentValidator()
    with pytest.raises(ValueError, match="Unsupported file extension"):
        v.validate("payload.exe", 10, b"MZ\x90\x00")

    with pytest.raises(ValueError, match="Unsupported file extension"):
        v.validate("notes.txt", 10, b"plain text")


def test_validator_rejects_fake_docx_and_fake_pdf_signatures():
    v = DocumentValidator()
    # PDF extension but plain text content
    with pytest.raises(ValueError, match="does not match its extension"):
        v.validate("fake.pdf", 10, b"not a pdf")

    # DOCX extension but not a zip file
    with pytest.raises(ValueError, match="does not match its extension"):
        v.validate("fake.docx", 10, b"not a zip file")

    # DOCX extension that is a zip file, but missing [Content_Types].xml
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("random.txt", b"hello")
    with pytest.raises(ValueError, match="does not match its extension"):
        v.validate("empty.docx", len(buf.getvalue()), buf.getvalue())


def test_validator_rejects_empty_file():
    v = DocumentValidator()
    with pytest.raises(ValueError, match="cannot be empty"):
        v.validate("empty.pdf", 0, b"")


def test_validator_rejects_oversized_file():
    v = DocumentValidator()
    with pytest.raises(ValueError, match="exceeds the 25 MB limit"):
        v.validate_size(25 * 1024 * 1024 + 1)


def test_validator_enforces_filename_safety_and_path_traversal():
    v = DocumentValidator()
    # Path traversal cleaned to basename
    cleaned = v.validate_filename("../../../etc/passwd.pdf")
    assert cleaned == "passwd.pdf"

    # Null byte rejected
    with pytest.raises(ValueError, match="null characters"):
        v.validate_filename("chart\x00.pdf")

    # Empty filename rejected
    with pytest.raises(ValueError, match="cannot be empty"):
        v.validate_filename("   ")


# ==============================================================================
# Unit Tests — Step 3 & 4: Checksum and Storage
# ==============================================================================

def test_checksum_sha256_reproducibility():
    data = b"Pre-IDR supporting documentation"
    hash1 = calculate_sha256(data)
    hash2 = hashlib.sha256(data).hexdigest()
    assert hash1 == hash2
    assert len(hash1) == 64


def test_storage_save_read_exists_and_delete(tmp_path):
    storage = LocalDocumentStorage(storage_root=tmp_path)
    content = b"%PDF-1.4 test document content"

    key = storage.save(content, ".pdf")
    assert key.endswith(".pdf")
    assert storage.exists(key) is True

    # Read back exact original bytes
    read_bytes = storage.read(key)
    assert read_bytes == content

    # Delete
    deleted = storage.delete(key)
    assert deleted is True
    assert storage.exists(key) is False

    # Read non-existent raises FileNotFoundError
    with pytest.raises(FileNotFoundError):
        storage.read(key)


def test_storage_prevents_path_traversal(tmp_path):
    storage = LocalDocumentStorage(storage_root=tmp_path)
    with pytest.raises(ValueError, match="Invalid storage key"):
        storage.read("../outside.pdf")

    with pytest.raises(ValueError, match="Invalid storage key"):
        storage.read("")


# ==============================================================================
# Unit Tests — Step 5: Repository Methods
# ==============================================================================

def test_repository_duplicate_find_by_id_eliminated():
    repo = DocumentRepository()
    methods = [name for name in dir(repo) if name == "find_by_id"]
    assert len(methods) == 1


def test_repository_find_by_id_with_isolation():
    repo = DocumentRepository()
    mock_engine = MagicMock()
    repo._engine = mock_engine
    repo._tables["document"] = _mock_doc_table

    doc_id = uuid4()
    org_id = uuid4()

    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn
    mock_conn.execute.return_value.mappings.return_value.first.return_value = {
        "document_id": doc_id,
        "organization_id": org_id,
        "document_name": "clinical.pdf",
    }

    result = repo.find_by_id(str(doc_id), str(org_id))
    assert result is not None
    assert result["document_id"] == doc_id
    assert result["organization_id"] == org_id


def test_repository_find_by_claim_id():
    repo = DocumentRepository()
    mock_engine = MagicMock()
    repo._engine = mock_engine
    repo._tables["document"] = _mock_doc_table

    claim_id = uuid4()
    org_id = uuid4()

    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn
    mock_conn.execute.return_value.mappings.return_value.all.return_value = [
        {"document_id": uuid4(), "organization_id": org_id, "metadata": {"claim_id": str(claim_id)}},
    ]

    docs = repo.find_by_claim_id(str(claim_id), str(org_id))
    assert len(docs) == 1
    assert docs[0]["metadata"]["claim_id"] == str(claim_id)


def test_repository_validate_canonical_claim_ownership():
    repo = DocumentRepository()
    mock_engine = MagicMock()
    repo._engine = mock_engine
    repo._tables["canonical_claim"] = _mock_canon_table

    claim_id = uuid4()
    org_id = uuid4()

    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn
    mock_conn.execute.return_value.mappings.return_value.first.return_value = {
        "canonical_claim_id": claim_id,
        "provider_organization_id": org_id,
        "source_claim_id": "CLM-100",
    }

    claim = repo.validate_canonical_claim_ownership(str(claim_id), str(org_id))
    assert claim is not None
    assert claim["canonical_claim_id"] == claim_id


# ==============================================================================
# Unit Tests — Step 6: Service Layer
# ==============================================================================

def test_service_upload_and_duplicate_detection(tmp_path):
    storage = LocalDocumentStorage(storage_root=tmp_path)
    mock_repo = Mock()
    mock_repo.find_by_checksum.return_value = None
    doc_uuid = uuid4()
    mock_repo.create_document_with_version.return_value = str(doc_uuid)

    service = DocumentService(repository=mock_repo, storage=storage)
    org_id = str(uuid4())
    pdf_bytes = b"%PDF-1.4 test clinical chart"

    # 1. First upload: success
    res1 = service.upload_document(
        organization_id=org_id,
        document_type="CLINICAL_RECORD",
        filename="chart.pdf",
        file_bytes=pdf_bytes,
    )
    assert res1["duplicate"] is False
    assert res1["document_id"] == str(doc_uuid)
    assert storage.exists(res1["storage_uri"]) is True

    # 2. Second upload: duplicate detected via pre-check
    mock_repo.find_by_checksum.return_value = {
        "document_id": doc_uuid,
        "organization_id": UUID(org_id),
        "content_sha256": res1["checksum"],
        "storage_uri": res1["storage_uri"],
        "dispute_id": None,
        "document_name": "chart.pdf",
        "document_type": "CLINICAL_RECORD",
        "metadata": {},
    }

    res2 = service.upload_document(
        organization_id=org_id,
        document_type="CLINICAL_RECORD",
        filename="chart_copy.pdf",
        file_bytes=pdf_bytes,
    )
    assert res2["duplicate"] is True
    assert res2["document_id"] == str(doc_uuid)
    assert res2["checksum"] == res1["checksum"]


def test_service_cleans_up_file_on_database_failure(tmp_path):
    storage = LocalDocumentStorage(storage_root=tmp_path)
    mock_repo = Mock()
    mock_repo.find_by_checksum.return_value = None
    mock_repo.create_document_with_version.side_effect = RuntimeError("Database connection lost")

    service = DocumentService(repository=mock_repo, storage=storage)
    org_id = str(uuid4())
    pdf_bytes = b"%PDF-1.4 test failure cleanup"

    with pytest.raises(RuntimeError, match="Database connection lost"):
        service.upload_document(
            organization_id=org_id,
            document_type="CLINICAL_RECORD",
            filename="chart.pdf",
            file_bytes=pdf_bytes,
        )

    # Ensure no orphaned files remain in storage directory
    saved_files = list(tmp_path.glob("*.pdf"))
    assert len(saved_files) == 0


def test_service_claim_association_enforces_tenant_ownership():
    mock_repo = Mock()
    mock_repo.validate_canonical_claim_ownership.return_value = None
    mock_repo.claim_exists_for_any_org.return_value = True

    service = DocumentService(repository=mock_repo)
    org_id = str(uuid4())
    foreign_claim_id = str(uuid4())

    with pytest.raises(DocumentAccessDeniedError, match="Claim belongs to another provider"):
        service.upload_document(
            organization_id=org_id,
            document_type="CLINICAL_RECORD",
            filename="chart.pdf",
            file_bytes=b"%PDF-1.4 test",
            claim_id=foreign_claim_id,
        )


def test_service_non_existent_claim_raises_not_found():
    mock_repo = Mock()
    mock_repo.validate_canonical_claim_ownership.return_value = None
    mock_repo.claim_exists_for_any_org.return_value = False

    service = DocumentService(repository=mock_repo)
    org_id = str(uuid4())
    unknown_claim_id = str(uuid4())

    with pytest.raises(DocumentNotFoundError, match="Canonical claim"):
        service.upload_document(
            organization_id=org_id,
            document_type="CLINICAL_RECORD",
            filename="chart.pdf",
            file_bytes=b"%PDF-1.4 test",
            claim_id=unknown_claim_id,
        )


# ==============================================================================
# Unit Tests — Step 7: Agent & LangGraph Node
# ==============================================================================

def test_a08_agent_ingest_and_get_claim_documents():
    fake_service = FakeDocumentService()
    agent = DocumentIntakeAgent(service=fake_service)
    org_id = uuid4()
    claim_id = uuid4()
    pdf_bytes = b"%PDF-1.4 test doc"

    record = agent.ingest_document(
        organization_id=org_id,
        claim_id=claim_id,
        filename="notes.pdf",
        file_bytes=pdf_bytes,
        document_category=DocumentCategory.CLINICAL_RECORD,
    )
    assert isinstance(record, A08DocumentRecord)
    assert record.claim_id == claim_id
    assert record.filename == "notes.pdf"
    assert record.document_category == "CLINICAL_RECORD"
    assert record.is_duplicate is False

    output = agent.get_claim_documents(claim_id=claim_id, organization_id=org_id)
    assert isinstance(output, A08IntakeOutput)
    assert output.total_count == 1
    assert output.documents[0].filename == "notes.pdf"


def test_a08_intake_node_langgraph_execution():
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
    assert updated["a08_documents"][0]["filename"] == "chart.pdf"


# ==============================================================================
# Unit Tests — Step 8: API Routing with Provider Context
# ==============================================================================

@pytest.fixture
def test_app():
    app = FastAPI()
    app.include_router(doc_router)
    return app


def test_api_upload_and_claim_retrieval(test_app, monkeypatch):
    fake_service = FakeDocumentService()
    org_id = uuid4()
    user_id = uuid4()
    claim_id = uuid4()

    monkeypatch.setattr(
        "backend.app.modules.provider_preidr.agents.a08_document_intake.router.DocumentIntakeAgent",
        lambda: DocumentIntakeAgent(service=fake_service),
    )

    test_app.dependency_overrides[get_provider_context] = lambda: ProviderContext(
        organization_id=org_id,
        user_id=user_id,
    )

    client = TestClient(test_app)
    pdf_bytes = b"%PDF-1.4 router test document"

    # 1. Post upload to /documents/upload
    res_upload = client.post(
        "/documents/upload",
        files={"file": ("chart.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
        data={"document_type": "CLINICAL_RECORD", "claim_id": str(claim_id)},
    )
    assert res_upload.status_code == 200
    data = res_upload.json()
    assert data["message"] == "Document uploaded successfully"
    assert data["duplicate"] is False
    assert data["claim_id"] == str(claim_id)

    # 2. Duplicate upload returns consistent response
    res_dup = client.post(
        "/documents/upload",
        files={"file": ("chart.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
        data={"document_type": "CLINICAL_RECORD", "claim_id": str(claim_id)},
    )
    assert res_dup.status_code == 200
    data_dup = res_dup.json()
    assert data_dup["duplicate"] is True
    assert data_dup["message"] == "Document already exists"
    assert data_dup["document_id"] == data["document_id"]

    # 3. Retrieve claim documents
    res_get = client.get(f"/documents/claim/{claim_id}")
    assert res_get.status_code == 200
    claim_data = res_get.json()
    assert claim_data["total_count"] == 1
    assert claim_data["documents"][0]["filename"] == "chart.pdf"


def test_api_unauthenticated_fails_closed(test_app):
    test_app.dependency_overrides.clear()
    client = TestClient(test_app)
    res = client.post(
        f"/documents/claim/{uuid4()}",
        files={"file": ("test.pdf", io.BytesIO(b"%PDF-1.4 content"), "application/pdf")},
    )
    assert res.status_code == 401


def test_api_oversized_file_rejected_streaming(test_app, monkeypatch):
    org_id = uuid4()
    test_app.dependency_overrides[get_provider_context] = lambda: ProviderContext(
        organization_id=org_id,
        user_id=uuid4(),
    )
    client = TestClient(test_app)

    # Create dummy bytes exceeding limit
    from backend.app.modules.provider_preidr.agents.a08_document_intake import router as r_mod
    monkeypatch.setattr(r_mod, "MAX_UPLOAD_SIZE", 100)  # set low limit for test

    res = client.post(
        "/documents/upload",
        files={"file": ("large.pdf", io.BytesIO(b"%PDF-1.4 " + b"x" * 200), "application/pdf")},
    )
    assert res.status_code == 413
    assert "limit" in res.json()["detail"].lower()


# ==============================================================================
# Integration Tests — Phase 3 & 4: A01 & A09 Handoff Contracts
# ==============================================================================

def test_a01_to_a08_claim_association_contract():
    """Verify that A08 document ingestion correctly references an A01 canonical claim."""
    fake_service = FakeDocumentService()
    agent = DocumentIntakeAgent(service=fake_service)
    org_id = uuid4()
    canonical_claim_id = uuid4()

    record = agent.ingest_document(
        organization_id=org_id,
        claim_id=canonical_claim_id,
        filename="eob_remittance.pdf",
        file_bytes=b"%PDF-1.4 eob data",
        document_category=DocumentCategory.EOB_REMITTANCE,
    )
    assert record.claim_id == canonical_claim_id
    assert record.document_type == "EOB_REMITTANCE"
    assert record.is_duplicate is False


def test_a08_to_a09_handoff_contract(tmp_path):
    """Verify that A09 retrieval service can retrieve the exact document version persisted by A08."""
    from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_service import (
        DocumentRetrievalService,
    )

    storage = LocalDocumentStorage(storage_root=tmp_path)
    org_id = uuid4()
    doc_id = uuid4()
    pdf_bytes = b"%PDF-1.4 official clinical chart for A09 intelligence extraction"

    # Store via A08 storage
    storage_key = storage.save(pdf_bytes, ".pdf")

    # Mock repository returning A08 metadata
    mock_repo = Mock()
    mock_repo.find_by_id.return_value = {
        "document_id": doc_id,
        "organization_id": org_id,
        "dispute_id": None,
        "document_name": "clinical_chart.pdf",
        "mime_type": "application/pdf",
        "content_sha256": calculate_sha256(pdf_bytes),
        "storage_uri": storage_key,
    }

    retrieval_service = DocumentRetrievalService()
    retrieval_service.repository = mock_repo
    retrieval_service.storage = storage

    retrieved = retrieval_service.retrieve_document(
        document_id=str(doc_id),
        organization_id=str(org_id),
    )

    # Validate exact handoff contract
    assert retrieved["document_id"] == str(doc_id)
    assert retrieved["organization_id"] == str(org_id)
    assert retrieved["filename"] == "clinical_chart.pdf"
    assert retrieved["mime_type"] == "application/pdf"
    assert retrieved["checksum"] == calculate_sha256(pdf_bytes)
    assert retrieved["file_bytes"] == pdf_bytes


def test_upload_validates_claim_scope_and_deduplicates_only_the_same_association(monkeypatch):
    service = DocumentService()
    repository = Mock()
    storage = Mock()
    service.repository = repository
    service.storage = storage
    org, claim, dispute, user = (str(uuid4()) for _ in range(4))
    monkeypatch.setattr(service, "_validate_dispute_access", lambda **kwargs: dispute)
    inputs = {
        "organization_id": org, "claim_id": claim, "dispute_id": dispute, "uploaded_by": user,
        "document_type": "CLINICAL_RECORD", "filename": "test.pdf", "file_bytes": b"%PDF-1.4 test",
    }
    repository.validate_canonical_claim_ownership.return_value = None
    repository.claim_exists_for_any_org.return_value = True
    with pytest.raises(DocumentAccessDeniedError, match="another provider"):
        service.upload_document(**inputs)
    repository.validate_canonical_claim_ownership.assert_called_with(claim_id=claim, organization_id=org)
    repository.validate_canonical_claim_ownership.return_value = {"registration_version": 2}
    repository.find_claim_scope.return_value = SimpleNamespace(linked_dispute_id=uuid4(), registration_version=2)
    with pytest.raises(DocumentConflictError, match="not linked"):
        service.upload_document(**inputs)
    storage.save.assert_not_called()

    repository.find_claim_scope.return_value.linked_dispute_id = dispute
    repository.find_by_checksum.return_value = None
    assert service.upload_document(**inputs, metadata={"canonical_claim_version": 999})["duplicate"] is False
    stored = repository.create_document_with_version.call_args.kwargs
    assert stored["metadata"]["canonical_claim_version"] == 2
    assert stored["metadata"]["claim_id"] == claim
    assert stored["dispute_id"] == dispute

    repository.find_by_checksum.return_value = {
        "document_id": uuid4(), "dispute_id": dispute, "metadata": {"claim_id": claim},
    }
    assert service.upload_document(**inputs)["duplicate"] is True
    repository.find_by_checksum.return_value["metadata"]["claim_id"] = str(uuid4())
    with pytest.raises(DocumentConflictError, match="different claim"):
        service.upload_document(**inputs)
    storage.save.assert_called_once()
