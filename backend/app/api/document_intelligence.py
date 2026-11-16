
import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    require_permission,
)

from backend.app.modules.payer_preidr.graph.preidr_workflow_graph import (
    _analyze_document_isolated,
)
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
    MAX_FILE_SIZE,
)
from backend.app.modules.payer_preidr.services.document_upload_service import (
    DocumentUploadError,
    validate_uploaded_document,
)
from backend.app.modules.payer_preidr.services.financial_amount_service import (
    decimal_safe_json_value,
)


router = APIRouter(
    prefix="/api/payer-preidr/documents",
    tags=["PY-02 Document Intelligence"],
)


@router.post("/analyze")
async def analyze_document(
    file: UploadFile = File(...),
    _actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_ANALYZE)),
):
    """
    Upload and analyze a healthcare dispute document.

    Supported formats:
    - PDF
    - DOCX
    - TXT

    Returns:
    - Document classification
    - Extracted claim information
    - Processing status
    - Manual review requirement
    """

    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="Uploaded filename is required.",
        )

    try:
        content = await file.read(MAX_FILE_SIZE + 1)
        validate_uploaded_document(file.filename, content)

        result = await _analyze_document_isolated(file.filename, content)

        return JSONResponse(content=decimal_safe_json_value({
            "success": True,
            "message": "Document processed successfully.",
            "data": result,
        }))

    except DocumentUploadError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from exc

    except DocumentExtractionError:
        raise HTTPException(
            status_code=400,
            detail="Document could not be processed.",
        ) from None

    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail="Document analysis exceeded its time limit.",
        ) from None

    except RuntimeError:
        raise HTTPException(
            status_code=503,
            detail="Document analysis is temporarily unavailable.",
        ) from None

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Document could not be processed.",
        ) from exc

    finally:
        await file.close()
