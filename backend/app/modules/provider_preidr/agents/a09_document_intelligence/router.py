"""FastAPI router for Agent A09: Document Intelligence."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from backend.app.modules.provider_preidr.agents.a09_document_intelligence.agent import (
    DocumentIntelligenceAgent,
)
from backend.app.modules.provider_preidr.schemas.document_intelligence import (
    RAGQuestionRequest,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.rag_service import (
    RAGService,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_service import (
    DocumentRetrievalService,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.word_extractor import (
    DOC_MIME,
    DOCX_MIME,
    WordExtractionError,
    extract_word,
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


@router.get("/preview/{document_id}", response_class=Response)
def preview_document(
    document_id: UUID,
    provider: ProviderContext = Depends(get_provider_context),
) -> Response:
    """Return a PDF or Word text preview within the authenticated provider scope."""
    try:
        document = DocumentRetrievalService().retrieve_document(
            document_id=str(document_id),
            organization_id=str(provider.organization_id),
        )
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(status_code=404, detail="Document preview unavailable.") from error
    mime_type = document["mime_type"]
    if mime_type in {DOC_MIME, DOCX_MIME}:
        try:
            content = extract_word(document)[0].page_content
        except WordExtractionError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        mime_type = "text/plain"
    elif mime_type == "application/pdf":
        content = document["file_bytes"]
    else:
        raise HTTPException(status_code=415, detail="Preview is available for PDF and Word documents.")
    return Response(
        content=content,
        media_type=mime_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/process/{document_id}")
def process_document(
    document_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Process a document through the A09 pipeline in the authenticated org scope."""
    try:
        clean_document_id = UUID(document_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid document ID format.")

    agent = DocumentIntelligenceAgent()
    try:
        result = agent.process_document(
            document_id=clean_document_id,
            organization_id=provider.organization_id,
        )
        return {
            "success": True,
            "message": "Document processed successfully.",
            "result": result.model_dump(mode="json"),
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Document intelligence processing failed: {error}",
        )


@router.post("/claim/{claim_id}")
def process_claim_documents(
    claim_id: str,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Process all documents associated with a canonical claim."""
    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = DocumentIntelligenceAgent()
    try:
        output = agent.process_claim_documents(
            claim_id=clean_claim_id,
            organization_id=provider.organization_id,
        )
        return output.model_dump(mode="json")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Claim document processing failed: {error}",
        )


@router.post("/rag/ask")
def ask_question(
    request: RAGQuestionRequest,
    provider: ProviderContext = Depends(get_provider_context),
):
    """Ask a question using A09 chunks scoped to the authenticated organization."""
    if request.dispute_id is not None:
        try:
            dispute_id = UUID(request.dispute_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid dispute ID format.")
        require_active_dispute_party(
            dispute_id=dispute_id,
            organization_id=provider.organization_id,
        )

    service = RAGService()
    try:
        answer = service.ask(
            question=request.question,
            organization_id=str(provider.organization_id),
            limit=request.limit,
            document_id=request.document_id,
            dispute_id=request.dispute_id,
        )
        return {
            "success": True,
            "question": request.question,
            "answer": answer,
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"RAG query failed: {error}")
    finally:
        service.close()

