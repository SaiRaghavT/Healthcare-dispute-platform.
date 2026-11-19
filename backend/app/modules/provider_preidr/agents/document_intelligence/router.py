"""FastAPI router for Agent A09: Document Intelligence."""

from __future__ import annotations

import os
from uuid import UUID

from fastapi import APIRouter, HTTPException

from backend.app.modules.provider_preidr.agents.document_intelligence.agent import (
    DocumentIntelligenceAgent,
)
from backend.app.modules.provider_preidr.schemas.document_intelligence import (
    RAGQuestionRequest,
)

router = APIRouter(
    prefix="/document-intelligence",
    tags=["Document Intelligence"],
)


def _resolve_provider_context() -> UUID:
    """Resolve provider organization ID."""
    org_str = os.getenv("DEV_PROVIDER_ORGANIZATION_ID", "11111111-1111-4111-8111-111111111111")
    try:
        return UUID(org_str.strip())
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=500,
            detail="Configured provider organization ID is invalid.",
        )


@router.get("/health")
def document_intelligence_health():
    return {
        "agent": "A09 Document Intelligence",
        "status": "healthy",
    }


@router.post("/process/{document_id}")
def process_document(document_id: str):
    """Process a single document through A09 intelligence pipeline."""
    org_id = _resolve_provider_context()

    try:
        clean_doc_id = UUID(document_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid document ID format.")

    agent = DocumentIntelligenceAgent()

    try:
        result = agent.process_document(
            document_id=clean_doc_id,
            organization_id=org_id,
        )
        return {
            "success": True,
            "message": "Document processed successfully.",
            "result": result.model_dump(mode="json"),
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Document intelligence processing failed: {error}")


@router.post("/claim/{claim_id}")
def process_claim_documents(claim_id: str):
    """Process all documents associated with a canonical claim."""
    org_id = _resolve_provider_context()

    try:
        clean_claim_id = UUID(claim_id.strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid claim ID format.")

    agent = DocumentIntelligenceAgent()

    try:
        output = agent.process_claim_documents(
            claim_id=clean_claim_id,
            organization_id=org_id,
        )
        return output.model_dump(mode="json")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Claim document processing failed: {error}")


@router.post("/rag/ask")
def ask_question(request: RAGQuestionRequest):
    """Ask a question against processed document vectors."""
    from backend.app.modules.provider_preidr.services.document_intelligence.rag_service import (
        RAGService,
    )

    org_id = _resolve_provider_context()
    service = RAGService()

    try:
        answer = service.answer_question(
            question=request.question,
            organization_id=str(org_id),
            document_id=request.document_id,
            dispute_id=request.dispute_id,
            limit=request.limit,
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
