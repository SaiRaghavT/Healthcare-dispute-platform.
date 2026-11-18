
import os
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from backend.app.modules.provider_preidr.services.document_processing.document_service import (
    DocumentService,
    DocumentNotFoundError,
    DocumentAccessDeniedError,
    DocumentConflictError,
)

router = APIRouter(prefix="/documents", tags=["Document Intake"])

document_service = DocumentService()


@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    document_type: str = Form("CASE_PACKET"),
    dispute_id: str | None = Form(None),
):
    organization_id = os.getenv("DEV_PROVIDER_ORGANIZATION_ID")
    uploaded_by = os.getenv("DEV_PROVIDER_USER_ID")

    if not organization_id or not uploaded_by:
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is not configured.",
        )
    
    # Normalize and validate dispute ID before reading the file
    if dispute_id is not None:
        dispute_id = dispute_id.strip()

        if not dispute_id:
            dispute_id = None
        else:
            try:
                dispute_id = str(UUID(dispute_id))
            except (ValueError, TypeError, AttributeError):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid dispute ID.",
                )

    file_bytes = await file.read()

    try:
        return document_service.upload_document(
            organization_id=organization_id,
            document_type=document_type,
            filename=file.filename or "",
            file_bytes=file_bytes,
            uploaded_by=uploaded_by,
            dispute_id=str(dispute_id) if dispute_id else None,
        )

    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))

    except DocumentAccessDeniedError as error:
        raise HTTPException(status_code=403, detail=str(error))

    except DocumentConflictError as error:
        raise HTTPException(status_code=409, detail=str(error))

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Document upload failed.",
        )
