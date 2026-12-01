from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile as StarletteUploadFile

from backend.app.modules.provider_preidr.agents.a08_document_intake import router as intake_router
from backend.app.modules.provider_preidr.agents.a09_document_intelligence import router as intelligence_router
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
)


ORG_ID = uuid4()
USER_ID = uuid4()
DOC_ID = uuid4()
DISPUTE_ID = uuid4()


def app_with_provider_context():
    app = FastAPI()
    app.include_router(intake_router.router, prefix="/api/v1/provider-preidr")
    app.include_router(intelligence_router.router, prefix="/api/v1/provider-preidr")
    app.dependency_overrides[get_provider_context] = lambda: ProviderContext(
        organization_id=ORG_ID,
        user_id=USER_ID,
    )
    return app


def test_upload_malformed_dispute_is_rejected_before_read_or_service(monkeypatch):
    service_calls = []
    read_calls = []
    monkeypatch.setattr(intake_router.DocumentIntakeAgent, "ingest_document",
                        lambda self, **kwargs: service_calls.append(kwargs))
    original_read = StarletteUploadFile.read

    async def count_read(self, *args, **kwargs):
        read_calls.append(True)
        return await original_read(self, *args, **kwargs)

    monkeypatch.setattr(StarletteUploadFile, "read", count_read)
    response = TestClient(app_with_provider_context()).post(
        "/api/v1/provider-preidr/documents/upload",
        files={"file": ("evidence.pdf", b"fake pdf", "application/pdf")},
        data={"dispute_id": "not-a-uuid"},
    )

    assert response.status_code == 400
    assert service_calls == []
    assert read_calls == []


def test_upload_without_dispute_preserves_legacy_service_contract(monkeypatch):
    captured = {}

    def upload(self, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(document_id=DOC_ID, is_duplicate=False, claim_id=None,
                               dispute_id=None, storage_uri="test.pdf", content_sha256="a" * 64,
                               document_name="evidence.pdf", document_type="CLINICAL_RECORD")

    monkeypatch.setattr(intake_router.DocumentIntakeAgent, "ingest_document", upload)
    response = TestClient(app_with_provider_context()).post(
        "/api/v1/provider-preidr/documents/upload",
        files={"file": ("evidence.pdf", b"fake pdf", "application/pdf")},
    )

    assert response.status_code == 200
    assert captured["organization_id"] == ORG_ID
    assert captured["uploaded_by"] == USER_ID
    assert captured["dispute_id"] is None


def test_upload_with_dispute_passes_authenticated_association(monkeypatch):
    captured = {}

    def upload(self, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(document_id=DOC_ID, is_duplicate=False, claim_id=None,
                               dispute_id=DISPUTE_ID, storage_uri="test.pdf", content_sha256="a" * 64,
                               document_name="evidence.pdf", document_type="CLINICAL_RECORD")

    monkeypatch.setattr(intake_router.DocumentIntakeAgent, "ingest_document", upload)
    response = TestClient(app_with_provider_context()).post(
        "/api/v1/provider-preidr/documents/upload",
        files={"file": ("evidence.pdf", b"fake pdf", "application/pdf")},
        data={"dispute_id": str(DISPUTE_ID)},
    )

    assert response.status_code == 200
    assert captured["organization_id"] == ORG_ID
    assert captured["uploaded_by"] == USER_ID
    assert captured["dispute_id"] == DISPUTE_ID


def test_a09_process_uses_authenticated_organization(monkeypatch):
    captured = {}

    def process_document(self, *, document_id, organization_id):
        captured.update(document_id=document_id, organization_id=organization_id)
        return SimpleNamespace(model_dump=lambda **kwargs: {"document_id": str(document_id)})

    monkeypatch.setattr(intelligence_router.DocumentIntelligenceAgent, "process_document", process_document)
    response = TestClient(app_with_provider_context()).post(
        f"/api/v1/provider-preidr/document-intelligence/process/{DOC_ID}"
    )

    assert response.status_code == 200
    assert captured == {"document_id": DOC_ID, "organization_id": ORG_ID}
