
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from backend.app.modules.provider_preidr.services.document_processing.document_service import (
    DocumentNotFoundError,
    DocumentAccessDeniedError,
    DocumentConflictError,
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
    document_type: str = Form("CASE_PACKET"),
    dispute_id: str | None = Form(None),
):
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
    from backend.app.modules.provider_preidr.services.document_processing.document_service import (
        DocumentAccessDeniedError, DocumentConflictError, DocumentNotFoundError, DocumentService,
    )

    try:
        return DocumentService().upload_document(
            organization_id=str(provider.organization_id),
            document_type=document_type,
            filename=file.filename or "",
            file_bytes=file_bytes,
            uploaded_by=str(provider.user_id),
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
