
import os

from fastapi import APIRouter, HTTPException

from backend.app.modules.provider_preidr.schemas.document_intelligence import (
    RAGQuestionRequest,
)

router = APIRouter(
    prefix="/document-intelligence",
    tags=["Document Intelligence"],
)


def get_provider_organization_id():
    organization_id = os.getenv("DEV_PROVIDER_ORGANIZATION_ID")

    if not organization_id or not organization_id.strip():
        raise HTTPException(
            status_code=500,
            detail="Development provider identity is not configured.",
        )

    return organization_id


@router.get("/health")
def document_intelligence_health():
    return {
        "agent": "A09 Document Intelligence",
        "status": "healthy",
    }


@router.post("/process/{document_id}")
def process_document(document_id: str):
    from backend.app.modules.provider_preidr.services.document_intelligence.document_intelligence_service import (
        DocumentIntelligenceService,
    )

    organization_id = get_provider_organization_id()

    service = DocumentIntelligenceService()

    try:
        result = service.process_document(
            document_id=document_id,
            organization_id=organization_id,
        )

        return {
            "success": True,
            "message": "Document processed successfully.",
            "result": result,
        }

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Document intelligence processing failed.",
        )

    finally:
        service.close()


@router.post("/ask")
def ask_document_question(request: RAGQuestionRequest):
    from backend.app.modules.provider_preidr.services.document_intelligence.rag_service import RAGService

    organization_id = get_provider_organization_id()

    rag_service = RAGService()

    try:
        result = rag_service.ask(
            question=request.question,
            organization_id=organization_id,
            limit=request.limit,
            document_id=request.document_id,
            dispute_id=request.dispute_id,
        )

        return {
            "success": True,
            "result": result,
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Document question answering failed.",
        )

    finally:
        rag_service.close()
