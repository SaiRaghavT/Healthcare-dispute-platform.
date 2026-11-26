
from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a10_evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceCategory,
    EvidenceDocumentInput,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.vector_store import (
    VectorStore,
)

from .evidence_matcher import RetrievedEvidenceChunk

if TYPE_CHECKING:
    from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
        DocumentRepository,
    )


class EvidenceRetrievalError(Exception):
    """Raised when evidence retrieval fails."""


class EvidenceRetrievalService:
    """
    Retrieves dispute documents from PostgreSQL and extracted
    evidence chunks from Qdrant for A10 assessment.

    This service is read-only.
    """

    def __init__(
        self,
        repository: DocumentRepository | None = None,
        vector_store: VectorStore | None = None,
    ):
        if repository is None:
            from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
                DocumentRepository,
            )

            repository = DocumentRepository()

        self.repository = repository
        self.vector_store = vector_store or VectorStore()

    def retrieve_evidence(
        self,
        dispute_id: UUID,
        organization_id: UUID,
    ) -> tuple[
        list[EvidenceDocumentInput],
        list[RetrievedEvidenceChunk],
    ]:
        """
        Retrieve documents and indexed evidence chunks
        for one dispute and organization.
        """

        dispute_id = UUID(str(dispute_id))
        organization_id = UUID(str(organization_id))

        try:
            document_records = self.repository.find_by_dispute_id(
                dispute_id=str(dispute_id),
                organization_id=str(organization_id),
            )

            raw_chunks = self.vector_store.retrieve_all_dispute_chunks(
                organization_id=str(organization_id),
                dispute_id=str(dispute_id),
            )

        except Exception as exc:
            raise EvidenceRetrievalError(
                "Unable to retrieve dispute evidence."
            ) from exc

        documents: list[EvidenceDocumentInput] = []

        document_ids: set[str] = set()

        for record in document_records:
            # The SQL query is scoped, but verify returned rows before
            # accepting them as evidence in case a repository changes.
            if str(record.get("organization_id")) != str(organization_id):
                continue

            if str(record.get("dispute_id")) != str(dispute_id):
                continue

            document_id = UUID(str(record["document_id"]))
            document_id_str = str(document_id)

            document_ids.add(document_id_str)

            metadata = record.get("metadata") or {}
            runs = metadata.get("document_intelligence_runs", [])
            latest_run = runs[-1] if isinstance(runs, list) and runs else None
            if isinstance(latest_run, dict) and isinstance(latest_run.get("result"), dict):
                latest_run = latest_run["result"]

            status_value = (
                latest_run.get("processing_status")
                if isinstance(latest_run, dict)
                else None
            )
            status_map = {
                "NOT_PROCESSED": DocumentProcessingStatus.NOT_PROCESSED,
                "COMPLETED": DocumentProcessingStatus.PROCESSED,
                "PARTIAL": DocumentProcessingStatus.PARTIAL,
                "FAILED": DocumentProcessingStatus.FAILED,
                "PROCESSING": DocumentProcessingStatus.PROCESSING,
                "UNKNOWN": DocumentProcessingStatus.UNKNOWN,
            }
            processing_status = status_map.get(
                str(status_value or "").strip().upper(),
                DocumentProcessingStatus.UNKNOWN,
            )

            classification = (
                latest_run.get("classification")
                if isinstance(latest_run, dict)
                else None
            )
            extracted_entities = (
                latest_run.get("extracted_entities", [])
                if isinstance(latest_run, dict)
                else []
            )
            processing_warnings = (
                latest_run.get("processing_warnings", [])
                if isinstance(latest_run, dict)
                else []
            )
            if isinstance(latest_run, dict) and latest_run.get("processing_error"):
                processing_warnings = [
                    *processing_warnings,
                    f"PROCESSING_ERROR:{latest_run['processing_error']}",
                ]

            extracted_metadata = {
                "classification": classification,
                "classification_confidence": (
                    latest_run.get("classification_confidence")
                    if isinstance(latest_run, dict)
                    else None
                ),
                "entities": extracted_entities,
                "financial_validation": (
                    latest_run.get("financial_validation")
                    if isinstance(latest_run, dict)
                    else None
                ),
                "page_count": (
                    latest_run.get("page_count")
                    if isinstance(latest_run, dict)
                    else None
                ),
                "indexed_chunk_count": (
                    latest_run.get("indexed_chunk_count")
                    if isinstance(latest_run, dict)
                    else None
                ),
                "processing_warnings": processing_warnings,
            }
            available_categories = _categories_for_classification(classification)

            document = EvidenceDocumentInput(
                document_id=document_id,
                dispute_id=dispute_id,
                file_name=record.get("document_name"),
                mime_type=record.get("mime_type"),
                document_type=classification or record.get("document_type"),
                processing_status=processing_status,
                extracted_metadata=extracted_metadata,
                available_categories=available_categories,
                created_at=record.get("created_at"),
            )

            documents.append(document)

        chunks: list[RetrievedEvidenceChunk] = []

        for raw_chunk in raw_chunks:
            if str(raw_chunk.get("organization_id")) != str(organization_id):
                continue

            if str(raw_chunk.get("dispute_id")) != str(dispute_id):
                continue

            document_id = str(raw_chunk["document_id"])

            # Only accept chunks belonging to documents
            # retrieved from the authorized PostgreSQL scope.
            if document_id not in document_ids:
                continue

            chunk = RetrievedEvidenceChunk(
                document_id=document_id,
                page_number=raw_chunk.get("page_number"),
                chunk_id=raw_chunk.get("point_id"),
                chunk_index=raw_chunk.get("chunk_index"),
                text=raw_chunk.get("content"),
                relevance_score=None,
            )

            chunks.append(chunk)
        return documents, chunks

    def close(self) -> None:
        """Close the Qdrant HTTP client."""

        self.vector_store.close()


def _categories_for_classification(
    classification: str | None,
) -> list[EvidenceCategory]:
    """Translate A09 document labels into A10 evidence categories."""
    if not classification:
        return []

    normalized = classification.strip().upper().replace("-", "_").replace(" ", "_")
    mapping = {
        "EOB": EvidenceCategory.PAYMENT,
        "REMITTANCE": EvidenceCategory.PAYMENT,
        "REMITTANCE_ADVICE": EvidenceCategory.PAYMENT,
        "PAYMENT_RECORD": EvidenceCategory.PAYMENT,
        "CLINICAL_RECORD": EvidenceCategory.CLINICAL,
        "MEDICAL_RECORD": EvidenceCategory.CLINICAL,
        "CONTRACT": EvidenceCategory.CONTRACT,
        "PROVIDER_CREDENTIALS": EvidenceCategory.PROVIDER_CREDENTIALS,
        "FACILITY_RECORD": EvidenceCategory.FACILITY_INFORMATION,
        "IDR_INITIATION": EvidenceCategory.IDR_INITIATION,
        "ENTITY_SELECTION": EvidenceCategory.ENTITY_SELECTION,
        "OFFER": EvidenceCategory.OFFER,
        "CORRESPONDENCE": EvidenceCategory.CORRESPONDENCE,
    }
    category = mapping.get(normalized)
    if category is None:
        return []

    return [category]
