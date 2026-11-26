"""FastAPI router for Agent A08: Document Intake."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from backend.app.modules.provider_preidr.agents.a08_document_intake.agent import (
    DocumentIntakeAgent,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.document_service import (
    DocumentAccessDeniedError,
    DocumentConflictError,
    DocumentNotFoundError,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
)

router = APIRouter(prefix="/documents", tags=["Document Intake"])


@router.post("/upload")
async def upload_document(
    provider: ProviderContext = Depends(get_provider_context),
    file: UploadFile = File(...),
    document_type: str = Form("CLINICAL_RECORD"),
    dispute_id: str | None = Form(None),
    claim_id: str | None = Form(None),
):
    """Upload and ingest a supporting document in the authenticated provider scope."""
    clean_dispute_id: UUID | None = None
    if dispute_id is not None and dispute_id.strip():
        try:
            clean_dispute_id = UUID(dispute_id.strip())
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid dispute ID format.")

    clean_claim_id: UUID | None = None
    if claim_id is not None and claim_id.strip():
        try:
            clean_claim_id = UUID(claim_id.strip())
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    file_bytes = await file.read()
    agent = DocumentIntakeAgent()

    try:
        record = agent.ingest_document(
            organization_id=provider.organization_id,
            claim_id=clean_claim_id,
            dispute_id=clean_dispute_id,
            filename=file.filename or "unnamed_document",
            file_bytes=file_bytes,
            document_category=document_type,
            uploaded_by=provider.user_id,
        )
        return {
            "message": "Document uploaded successfully",
            "document_id": str(record.document_id),
            "duplicate": record.is_duplicate,
            "claim_id": str(record.claim_id) if record.claim_id else None,
            "dispute_id": str(record.dispute_id) if record.dispute_id else None,
            "storage_uri": record.storage_uri,
            "checksum": record.content_sha256,
        }
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))
    except DocumentConflictError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Document upload failed: {error}")


@router.post("/claim/{claim_id}")
async def upload_claim_document(
    claim_id: str,
    provider: ProviderContext = Depends(get_provider_context),
    file: UploadFile = File(...),
    document_type: str = Form("CLINICAL_RECORD"),
    notes: str | None = Form(None),
):
    """Upload a document associated with a canonical claim."""
    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    file_bytes = await file.read()
    agent = DocumentIntakeAgent()
    try:
        record = agent.ingest_document(
            organization_id=provider.organization_id,
            claim_id=clean_claim_id,
            filename=file.filename or "unnamed_document",
            file_bytes=file_bytes,
            document_category=document_type,
            uploaded_by=provider.user_id,
            notes=notes,
        )
        return record.model_dump(mode="json")
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))
    except DocumentConflictError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Claim document upload failed: {error}")


@router.get("/claim/{claim_id}")
def get_claim_documents(
    claim_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Retrieve claim documents within the authenticated provider organization."""
    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = DocumentIntakeAgent()
    output = agent.get_claim_documents(
        claim_id=clean_claim_id,
        organization_id=provider.organization_id,
    )
    return output.model_dump(mode="json")

