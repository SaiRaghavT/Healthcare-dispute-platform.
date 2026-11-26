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
    monkeypatch.setattr(
        intake_router.document_service,
        "upload_document",
        lambda **kwargs: service_calls.append(kwargs),
    )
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

    def upload(**kwargs):
        captured.update(kwargs)
        return {"document_id": str(DOC_ID), "duplicate": False}

    monkeypatch.setattr(intake_router.document_service, "upload_document", upload)
    response = TestClient(app_with_provider_context()).post(
        "/api/v1/provider-preidr/documents/upload",
        files={"file": ("evidence.pdf", b"fake pdf", "application/pdf")},
    )

    assert response.status_code == 200
    assert captured["organization_id"] == str(ORG_ID)
    assert captured["uploaded_by"] == str(USER_ID)
    assert captured["dispute_id"] is None


def test_upload_with_dispute_passes_authenticated_association(monkeypatch):
    captured = {}

    def upload(**kwargs):
        captured.update(kwargs)
        return {"document_id": str(DOC_ID), "dispute_id": str(DISPUTE_ID)}

    monkeypatch.setattr(intake_router.document_service, "upload_document", upload)
    response = TestClient(app_with_provider_context()).post(
        "/api/v1/provider-preidr/documents/upload",
        files={"file": ("evidence.pdf", b"fake pdf", "application/pdf")},
        data={"dispute_id": str(DISPUTE_ID)},
    )

    assert response.status_code == 200
    assert captured["organization_id"] == str(ORG_ID)
    assert captured["uploaded_by"] == str(USER_ID)
    assert captured["dispute_id"] == str(DISPUTE_ID)


def test_a09_process_uses_authenticated_organization(monkeypatch):
    captured = {}

    class FakeService:
        def process_document(self, *, document_id, organization_id):
            captured.update(document_id=document_id, organization_id=organization_id)
            return {"document_id": document_id}

        def close(self):
            pass

    monkeypatch.setattr(intelligence_router, "DocumentIntelligenceService", FakeService)
    response = TestClient(app_with_provider_context()).post(
        f"/api/v1/provider-preidr/document-intelligence/process/{DOC_ID}"
    )

    assert response.status_code == 200
    assert captured["organization_id"] == str(ORG_ID)
