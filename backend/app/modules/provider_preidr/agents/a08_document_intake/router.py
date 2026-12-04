"""FastAPI router for Agent A08: Document Intake."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile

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

MAX_UPLOAD_SIZE = 25 * 1024 * 1024  # 25 MB


async def read_upload_file_safely(file: UploadFile, max_size: int | None = None) -> bytes:
    """Read uploaded file in chunks to enforce size limit before buffering entire payload."""
    limit = max_size if max_size is not None else MAX_UPLOAD_SIZE
    buffer = bytearray()
    chunk_size = 64 * 1024  # 64 KB chunks
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds the {limit // (1024 * 1024) if limit >= 1024*1024 else limit} limit.",
            )
    if len(buffer) == 0:
        raise HTTPException(status_code=400, detail="File cannot be empty.")
    return bytes(buffer)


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

    file_bytes = await read_upload_file_safely(file)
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
        msg = "Document already exists" if record.is_duplicate else "Document uploaded successfully"
        return {
            "message": msg,
            "document_id": str(record.document_id),
            "duplicate": record.is_duplicate,
            "claim_id": str(record.claim_id) if record.claim_id else None,
            "dispute_id": str(record.dispute_id) if record.dispute_id else None,
            "storage_uri": record.storage_uri,
            "checksum": record.content_sha256,
            "document_name": record.document_name,
            "document_type": record.document_type,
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

    file_bytes = await read_upload_file_safely(file)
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
    try:
        output = agent.get_claim_documents(
            claim_id=clean_claim_id,
            organization_id=provider.organization_id,
        )
        return output.model_dump(mode="json")
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))


@router.delete("/claim/{claim_id}/{document_id}", status_code=204)
def remove_claim_document(
    claim_id: UUID,
    document_id: UUID,
    provider: ProviderContext = Depends(get_provider_context),
) -> Response:
    try:
        removed = DocumentIntakeAgent().service.remove_claim_document(
            claim_id=claim_id, document_id=document_id,
            organization_id=provider.organization_id, user_id=provider.user_id,
        )
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    if not removed:
        raise HTTPException(status_code=404, detail="Document is not linked to this claim.")
    return Response(status_code=204)


@router.get("/dispute/{dispute_id}")
def get_dispute_documents(
    dispute_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Retrieve documents associated with a dispute within the authenticated organization."""
    try:
        clean_dispute_id = UUID(dispute_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid dispute ID format.")

    agent = DocumentIntakeAgent()
    try:
        records = agent.get_dispute_documents(
            dispute_id=clean_dispute_id,
            organization_id=provider.organization_id,
        )
        return {
            "dispute_id": str(clean_dispute_id),
            "organization_id": str(provider.organization_id),
            "documents": [r.model_dump(mode="json") for r in records],
            "total_count": len(records),
        }
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))


@router.get("")
def list_organization_documents(
    provider: ProviderContext = Depends(get_provider_context),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """List documents owned by the caller's organization."""
    agent = DocumentIntakeAgent()
    raw_docs = agent.service.list_organization_documents(
        organization_id=str(provider.organization_id),
        limit=limit,
        offset=offset,
    )
    return {
        "organization_id": str(provider.organization_id),
        "documents": raw_docs,
        "count": len(raw_docs),
        "limit": limit,
        "offset": offset,
    }


@router.get("/{document_id}")
def get_document_detail(
    document_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Retrieve metadata for a specific document."""
    try:
        clean_doc_id = UUID(document_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid document ID format.")

    agent = DocumentIntakeAgent()
    try:
        record = agent.get_document(
            document_id=clean_doc_id,
            organization_id=provider.organization_id,
        )
        if not record:
            raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
        return record.model_dump(mode="json")
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))


@router.get("/{document_id}/versions")
def get_document_versions(
    document_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Retrieve all versions of a document."""
    try:
        clean_doc_id = UUID(document_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid document ID format.")

    agent = DocumentIntakeAgent()
    try:
        versions = agent.get_document_versions(
            document_id=clean_doc_id,
            organization_id=provider.organization_id,
        )
        return {
            "document_id": str(clean_doc_id),
            "versions": versions,
            "total_versions": len(versions),
        }
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))
