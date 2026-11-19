
from fastapi import APIRouter, Depends, HTTPException

from backend.app.modules.provider_preidr.schemas.document_intelligence import (
    RAGQuestionRequest,
)

from backend.app.modules.provider_preidr.services.document_intelligence.document_intelligence_service import (
    DocumentIntelligenceService,
)

from backend.app.modules.provider_preidr.services.document_intelligence.rag_service import (
    RAGService,
)
from backend.app.modules.provider_preidr.services.provider_context import (
    ProviderContext,
    get_provider_context,
    require_active_dispute_party,
)


router = APIRouter(
    prefix="/document-intelligence",
    tags=["Document Intelligence"],
)


@router.get("/health")
def document_intelligence_health():
    return {
        "agent": "A09 Document Intelligence",
        "status": "healthy",
    }


@router.post("/process/{document_id}")
def process_document(
    document_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):

    service = DocumentIntelligenceService()

    try:
        result = service.process_document(
            document_id=document_id,
            organization_id=str(provider.organization_id),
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
def ask_document_question(
    request: RAGQuestionRequest,
    provider: ProviderContext = Depends(get_provider_context),
):
    if request.dispute_id is not None:
        require_active_dispute_party(
            dispute_id=request.dispute_id,
            organization_id=provider.organization_id,
        )

    rag_service = RAGService()

    try:
        result = rag_service.ask(
            question=request.question,
            organization_id=str(provider.organization_id),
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
