import os

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from backend.app.modules.provider_preidr.services.document_processing.document_service import (
    DocumentService,
)

router = APIRouter(prefix="/documents", tags=["Document Intake"])

document_service = DocumentService()


@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    document_type: str = Form("CASE_PACKET"),
):
    organization_id = os.getenv("DEV_PROVIDER_ORGANIZATION_ID")
    uploaded_by = os.getenv("DEV_PROVIDER_USER_ID")

    if not organization_id or not uploaded_by:
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is not configured.",
        )

    file_bytes = await file.read()

    try:
        return document_service.upload_document(
            organization_id=organization_id,
            document_type=document_type,
            filename=file.filename or "",
            file_bytes=file_bytes,
            uploaded_by=uploaded_by,
        )

    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Document upload failed.",
        )