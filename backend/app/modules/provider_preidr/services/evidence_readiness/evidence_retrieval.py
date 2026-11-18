
from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from backend.app.modules.provider_preidr.agents.evidence_readiness.schemas import (
    DocumentProcessingStatus,
    EvidenceDocumentInput,
)

from backend.app.modules.provider_preidr.services.document_intelligence.vector_store import (
    VectorStore,
)

from .evidence_matcher import RetrievedEvidenceChunk

if TYPE_CHECKING:
    from backend.app.modules.provider_preidr.services.document_processing.repository import (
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
            from backend.app.modules.provider_preidr.services.document_processing.repository import (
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

            document = EvidenceDocumentInput(
                document_id=document_id,
                dispute_id=dispute_id,
                file_name=record.get("document_name"),
                mime_type=record.get("mime_type"),
                document_type=record.get("document_type"),
                processing_status=DocumentProcessingStatus.UNKNOWN,
                extracted_metadata={},
                available_categories=[],
                created_at=record.get("created_at"),
            )

            documents.append(document)

        chunks: list[RetrievedEvidenceChunk] = []

        processed_document_ids: set[str] = set()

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
            processed_document_ids.add(document_id)

        # Mark a document processed only when at least one
        # corresponding indexed chunk is available.
        documents = [
            document.model_copy(
                update={
                    "processing_status": (
                        DocumentProcessingStatus.PROCESSED
                        if str(document.document_id)
                        in processed_document_ids
                        else DocumentProcessingStatus.UNKNOWN
                    )
                }
            )
            for document in documents
        ]

        return documents, chunks

    def close(self) -> None:
        """Close the Qdrant HTTP client."""

        self.vector_store.close()
