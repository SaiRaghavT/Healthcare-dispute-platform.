"""Agent A09: Document Intelligence Agent.

Coordinates OCR, document classification, entity and metadata extraction,
financial consistency validation, and vector indexing for supporting documents.
Emits structured A09 handoff records for A10 (Evidence Readiness) and downstream agents.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import logging
from typing import Any
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a09_document_intelligence.schemas import (
    ClaimDocumentIntelligenceOutput,
    DocumentIntelligenceResult,
    ExtractedEntity,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_intelligence_service import (
    DocumentIntelligenceService,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.llm_extractor import (
    LLMDocumentIntelligenceService,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.document_service import (
    DocumentService,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.word_extractor import (
    WordExtractionError,
)

logger = logging.getLogger(__name__)


class DocumentIntelligenceAgent:
    """Agent A09 orchestrator for document intelligence."""

    def __init__(
        self,
        intelligence_service: DocumentIntelligenceService | None = None,
        document_service: DocumentService | None = None,
        llm_service: LLMDocumentIntelligenceService | None = None,
    ) -> None:
        self.service = intelligence_service or DocumentIntelligenceService()
        self.doc_service = document_service or DocumentService()
        self.llm_service = llm_service or LLMDocumentIntelligenceService()

    def process_document(
        self,
        *,
        document_id: UUID,
        organization_id: UUID,
        claim_id: UUID | None = None,
    ) -> DocumentIntelligenceResult:
        """Run complete document intelligence pipeline for one document."""
        # 1. Retrieve and extract text/pages
        doc_meta = self.doc_service.get_document(str(document_id), str(organization_id))
        self.doc_service.record_document_intelligence_result(
            document_id=str(document_id),
            organization_id=str(organization_id),
            result={
                "processing_status": "PROCESSING",
                "processing_started_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        resolved_claim_id = claim_id
        if not resolved_claim_id and doc_meta and doc_meta.get("metadata"):
            cid_str = doc_meta["metadata"].get("claim_id")
            if cid_str:
                try:
                    resolved_claim_id = UUID(str(cid_str))
                except (ValueError, TypeError):
                    pass

        try:
            extracted_docs = self.service.retrieve_and_extract(
                document_id=str(document_id),
                organization_id=str(organization_id),
            )
        except Exception as exc:
            logger.exception("Document extraction failed for %s", document_id)
            try:
                self.doc_service.record_document_intelligence_result(
                    document_id=str(document_id),
                    organization_id=str(organization_id),
                    result={
                        "processing_status": "FAILED",
                        "processing_error": type(exc).__name__,
                        "processed_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
            except Exception:
                logger.exception(
                    "Unable to persist failed processing status for %s",
                    document_id,
                )
            if isinstance(exc, WordExtractionError):
                raise
            raise RuntimeError(
                f"Document extraction failed for {document_id}."
            ) from exc

        # 2. Classify document
        processing_warnings: list[str] = []
        classification_result = {"document_type": "OTHER", "confidence": 0.5}
        try:
            classification_result = self.service.classify_document(extracted_docs)
        except Exception as exc:
            logger.warning("Classification failed for %s: %s", document_id, exc)
            processing_warnings.append("CLASSIFICATION_FAILED")

        doc_type = classification_result.get("document_type", "OTHER")
        confidence = Decimal(str(round(classification_result.get("confidence", 0.5), 2)))

        # 3. Extract metadata / entities
        entities: list[ExtractedEntity] = []
        financial_validation: dict[str, Any] | None = None

        if doc_type in {"EOB", "ERA"}:
            try:
                metadata: dict[str, Any] = {}
                conflicting_fields: set[str] = set()
                for page in extracted_docs:
                    metadata_result = self.service.extract_metadata([page], doc_type)
                    for field, value in metadata_result.get("metadata", {}).items():
                        if field not in metadata or metadata[field] is None:
                            metadata[field] = value
                        if value is None:
                            continue
                        if metadata[field] != value:
                            conflicting_fields.add(field)
                        entities.append(ExtractedEntity(
                            field_name=field, extracted_value=str(value), confidence=Decimal("0.95"),
                            page_number=page.metadata["page_number"],
                        ))
                if conflicting_fields:
                    processing_warnings.append("CONFLICTING_EOB_FIELDS_REVIEW_REQUIRED")
                else:
                    financial_validation = self.service.validate_financial_data({"metadata": metadata})
            except Exception as exc:
                logger.warning("EOB metadata extraction failed for %s: %s", document_id, exc)
                processing_warnings.append("METADATA_EXTRACTION_FAILED")

        # 3b. LLM Semantic Understanding (Medical necessity, denial reasons, and unstructured codes)
        if self.llm_service.is_available():
            try:
                existing_fields = {e.field_name for e in entities}
                for page in extracted_docs:
                    llm_type, llm_conf, llm_entities = self.llm_service.analyze_document_text(
                        text=page.page_content, page_number=page.metadata["page_number"],
                    )
                    if (doc_type == "OTHER" or llm_conf > confidence) and llm_type != "OTHER":
                        doc_type = llm_type
                        confidence = llm_conf
                    entities.extend(
                        entity for entity in llm_entities
                        if entity.field_name not in existing_fields or entity.field_name in {"carc", "rarc", "denial_reason"}
                    )
            except Exception as exc:
                logger.warning("LLM semantic extraction failed for %s: %s", document_id, exc)
                processing_warnings.append("LLM_EXTRACTION_FAILED")

        if confidence < Decimal("0.5") or any(entity.confidence < Decimal("0.5") for entity in entities):
            processing_warnings.append("LOW_CONFIDENCE_REVIEW_REQUIRED")

        # 4. Text preview & chunking / vector indexing (graceful fallback if vector DB offline)
        ocr_preview = "\n".join(d.page_content for d in extracted_docs[:2])[:2000]
        indexed_count = 0
        try:
            chunks = self.service.chunk_document(extracted_docs)
            dispute_id = (doc_meta or {}).get("dispute_id")
            indexed_count = self.service.index_document(
                chunks=chunks,
                organization_id=str(organization_id),
                dispute_id=str(dispute_id) if dispute_id else None,
            )
        except Exception as exc:
            logger.info("Vector indexing skipped for %s (vector store offline or mock): %s", document_id, exc)
            processing_warnings.append("VECTOR_INDEXING_FAILED")

        if indexed_count == 0 and "VECTOR_INDEXING_FAILED" not in processing_warnings:
            processing_warnings.append("NO_INDEXED_CHUNKS")

        result = DocumentIntelligenceResult(
            document_id=document_id,
            claim_id=resolved_claim_id,
            classification=doc_type,
            classification_confidence=confidence,
            extracted_entities=entities,
            financial_validation=financial_validation,
            page_count=len(extracted_docs),
            ocr_preview=ocr_preview,
            indexed_chunk_count=indexed_count,
            processing_status=("COMPLETED" if not processing_warnings else "PARTIAL"),
            processing_warnings=processing_warnings,
            processed_at=datetime.now(timezone.utc),
        )

        self.doc_service.record_document_intelligence_result(
            document_id=str(document_id),
            organization_id=str(organization_id),
            result=result.model_dump(mode="json"),
        )
        return result

    def process_claim_documents(
        self,
        *,
        claim_id: UUID,
        organization_id: UUID,
    ) -> ClaimDocumentIntelligenceOutput:
        """Run intelligence pipeline on all documents associated with a canonical claim."""
        docs = self.doc_service.list_claim_documents(
            claim_id=str(claim_id),
            organization_id=str(organization_id),
        )

        results: list[DocumentIntelligenceResult] = []
        for d in docs:
            doc_id = UUID(str(d["document_id"]))
            res = self.process_document(
                document_id=doc_id,
                organization_id=organization_id,
                claim_id=claim_id,
            )
            results.append(res)

        return ClaimDocumentIntelligenceOutput(
            claim_id=claim_id,
            organization_id=organization_id,
            documents=results,
            total_documents_processed=len(results),
            status="COMPLETED",
            executed_at=datetime.now(timezone.utc),
        )


def run_a09_document_intelligence(
    *,
    document_id: UUID,
    organization_id: UUID,
    claim_id: UUID | None = None,
    service: DocumentIntelligenceService | None = None,
) -> DocumentIntelligenceResult:
    """Convenience runner for single document intelligence."""
    agent = DocumentIntelligenceAgent(intelligence_service=service)
    return agent.process_document(
        document_id=document_id,
        organization_id=organization_id,
        claim_id=claim_id,
    )


def a09_intelligence_node(state: dict[str, Any]) -> dict[str, Any]:
    """LangGraph node callable for A09 Document Intelligence."""
    claim_id_raw = state.get("claim_id")
    org_id_raw = state.get("organization_id")
    docs_in_state = state.get("a08_documents", [])

    if not org_id_raw:
        return state

    org_id = UUID(str(org_id_raw))
    claim_id = UUID(str(claim_id_raw)) if claim_id_raw else None
    agent = DocumentIntelligenceAgent()

    results: list[dict[str, Any]] = []
    for d in docs_in_state:
        doc_id = UUID(str(d["document_id"]))
        res = agent.process_document(
            document_id=doc_id,
            organization_id=org_id,
            claim_id=claim_id,
        )
        results.append(res.model_dump(mode="json"))

    state["a09_intelligence"] = results
    state["a09_status"] = "COMPLETED"
    return state
