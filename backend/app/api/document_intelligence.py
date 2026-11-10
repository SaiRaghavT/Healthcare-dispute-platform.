
from fastapi import APIRouter, File, HTTPException, UploadFile

from backend.app.modules.payer_preidr.agents.document_intelligence_agent import (
    document_intelligence_agent,
)
from backend.app.modules.payer_preidr.services.document_extraction_service import (
    DocumentExtractionError,
)


router = APIRouter(
    prefix="/api/payer-preidr/documents",
    tags=["PY-02 Document Intelligence"],
)


@router.post("/analyze")
async def analyze_document(file: UploadFile = File(...)):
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
        content = await file.read()

        result = document_intelligence_agent.process_document(
            filename=file.filename,
            content=content,
        )

        return {
            "success": True,
            "message": "Document processed successfully.",
            "data": result,
        }

    except DocumentExtractionError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from exc

    finally:
        await file.close()
