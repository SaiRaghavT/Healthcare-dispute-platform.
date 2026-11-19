"""FastAPI router for Agent A08: Document Intake."""

from __future__ import annotations

import os
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from backend.app.modules.provider_preidr.agents.document_intake.agent import (
    DocumentIntakeAgent,
)
from backend.app.modules.provider_preidr.agents.document_intake.schemas import (
    DocumentCategory,
)
from backend.app.modules.provider_preidr.services.document_processing.document_service import (
    DocumentAccessDeniedError,
    DocumentConflictError,
    DocumentNotFoundError,
    DocumentService,
)

router = APIRouter(prefix="/documents", tags=["Document Intake"])


def _resolve_provider_context() -> tuple[UUID, UUID | None]:
    """Resolve provider organization and user context."""
    org_str = os.getenv("DEV_PROVIDER_ORGANIZATION_ID", "11111111-1111-4111-8111-111111111111")
    user_str = os.getenv("DEV_PROVIDER_USER_ID")

    try:
        org_id = UUID(org_str.strip())
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=500,
            detail="Configured provider organization ID is invalid.",
        )

    user_id = None
    if user_str and user_str.strip():
        try:
            user_id = UUID(user_str.strip())
        except (ValueError, TypeError):
            pass

    return org_id, user_id


@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    document_type: str = Form("CLINICAL_RECORD"),
    dispute_id: str | None = Form(None),
    claim_id: str | None = Form(None),
):
    """Upload and ingest a supporting document."""
    org_id, user_id = _resolve_provider_context()

    # Validate dispute ID if given
    clean_dispute_id: str | None = None
    if dispute_id and dispute_id.strip():
        try:
            clean_dispute_id = str(UUID(dispute_id.strip()))
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid dispute ID format.")

    # Validate claim ID if given
    clean_claim_id: UUID | None = None
    if claim_id and claim_id.strip():
        try:
            clean_claim_id = UUID(claim_id.strip())
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    file_bytes = await file.read()
    agent = DocumentIntakeAgent()

    try:
        record = agent.ingest_document(
            organization_id=org_id,
            claim_id=clean_claim_id,
            dispute_id=UUID(clean_dispute_id) if clean_dispute_id else None,
            filename=file.filename or "unnamed_document",
            file_bytes=file_bytes,
            document_category=document_type,
            uploaded_by=user_id,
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
    file: UploadFile = File(...),
    document_type: str = Form("CLINICAL_RECORD"),
    notes: str | None = Form(None),
):
    """Direct upload endpoint explicitly binding to a canonical claim."""
    org_id, user_id = _resolve_provider_context()

    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    file_bytes = await file.read()
    agent = DocumentIntakeAgent()

    try:
        record = agent.ingest_document(
            organization_id=org_id,
            claim_id=clean_claim_id,
            filename=file.filename or "unnamed_document",
            file_bytes=file_bytes,
            document_category=document_type,
            uploaded_by=user_id,
            notes=notes,
        )
        return record.model_dump(mode="json")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Claim document upload failed: {error}")


@router.get("/claim/{claim_id}")
def get_claim_documents(claim_id: str):
    """Retrieve all supporting documents associated with a canonical claim."""
    org_id, _ = _resolve_provider_context()

    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = DocumentIntakeAgent()
    output = agent.get_claim_documents(claim_id=clean_claim_id, organization_id=org_id)
    return output.model_dump(mode="json")
