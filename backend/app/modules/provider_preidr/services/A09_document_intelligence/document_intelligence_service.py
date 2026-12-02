
from backend.app.modules.provider_preidr.services.A09_document_intelligence.retrieval_service import (
    DocumentRetrievalService,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.pdf_extractor import (
    PDFExtractor,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.text_chunker import (
    TextChunker,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.embedding_service import (
    EmbeddingService,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.vector_store import (
    VectorStore,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.document_classifier import (
    DocumentClassifier,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.metadata_extractor import (
    MetadataExtractor,
)

from backend.app.modules.provider_preidr.services.A09_document_intelligence.financial_validator import (
    FinancialValidator,
)
from backend.app.modules.provider_preidr.services.A09_document_intelligence.word_extractor import (
    DOC_MIME,
    DOCX_MIME,
    extract_word,
)


class DocumentIntelligenceService:

    def __init__(self):

        # Document retrieval and extraction
        self.retrieval_service = DocumentRetrievalService()
        self.pdf_extractor = PDFExtractor()

        # Document understanding
        self.classifier = DocumentClassifier()
        self.metadata_extractor = MetadataExtractor()
        self.financial_validator = FinancialValidator()

        # RAG components
        self.text_chunker = TextChunker()
        self.embedding_service = EmbeddingService()
        self.vector_store = VectorStore()

    # --------------------------------------------------
    # STEP 1: RETRIEVE DOCUMENT AND EXTRACT TEXT
    # --------------------------------------------------

    def retrieve_and_extract(
        self,
        document_id: str,
        organization_id: str,
    ) -> list:

        document = self.retrieval_service.retrieve_document(
            document_id=document_id,
            organization_id=organization_id,
        )

        mime_type = document["mime_type"]

        if mime_type == "application/pdf":

            extracted_documents = self.pdf_extractor.extract(
                file_bytes=document["file_bytes"],
                document_id=document["document_id"],
                source=document["filename"],
            )

        elif mime_type in {DOC_MIME, DOCX_MIME}:
            extracted_documents = extract_word(document)
        else:
            raise ValueError(
                f"Unsupported document format: {mime_type}"
            )

        for extracted_document in extracted_documents:
            extracted_document.metadata["dispute_id"] = document.get("dispute_id")
        return extracted_documents

    # --------------------------------------------------
    # STEP 2: DOCUMENT CLASSIFICATION
    # --------------------------------------------------

    def classify_document(
        self,
        extracted_documents: list,
    ) -> dict:

        return self.classifier.classify(
            extracted_documents
        )

    # --------------------------------------------------
    # STEP 3: METADATA EXTRACTION
    # --------------------------------------------------

    def extract_metadata(
        self,
        extracted_documents: list,
        document_type: str,
    ) -> dict:

        full_text = "\n".join(
            document.page_content
            for document in extracted_documents
        )

        if document_type in {"EOB", "ERA"}:

            return self.metadata_extractor.extract_eob_metadata(
                full_text
            )

        raise ValueError(
            f"Metadata extraction not yet supported for: {document_type}"
        )

    # --------------------------------------------------
    # STEP 4: FINANCIAL VALIDATION
    # --------------------------------------------------

    def validate_financial_data(
        self,
        metadata_result: dict,
    ) -> dict:

        extracted_metadata = metadata_result["metadata"]

        return self.financial_validator.validate_eob(
            extracted_metadata
        )

    # --------------------------------------------------
    # STEP 5: TEXT CHUNKING
    # --------------------------------------------------

    def chunk_document(
        self,
        extracted_documents: list,
    ) -> list:

        return self.text_chunker.chunk_documents(
            extracted_documents
        )

    # --------------------------------------------------
    # STEP 6: EMBEDDING GENERATION
    # --------------------------------------------------

    def generate_embeddings(
        self,
        chunks: list,
    ) -> list:

        return self.embedding_service.embed_documents(
            chunks
        )

    # --------------------------------------------------
    # STEP 7: STORE VECTORS IN QDRANT
    # --------------------------------------------------

    def index_document(
        self,
        chunks: list,
        organization_id: str,
        dispute_id: str | None,
    ) -> int:

        if not chunks:
            return 0

        # Ensure the collection exists
        self.vector_store.create_collection()

        # Generate embeddings
        embedded_chunks = self.generate_embeddings(
            chunks
        )

        # Store vectors with document metadata
        stored_count = self.vector_store.store_embeddings(
            embedded_chunks=embedded_chunks,
            organization_id=organization_id,
            dispute_id=dispute_id,
        )

        return stored_count

    # --------------------------------------------------
    # STEP 8: RAG SEMANTIC RETRIEVAL
    # --------------------------------------------------

    def search_documents(
        self,
        query: str,
        organization_id: str,
        limit: int = 5,
        document_id: str | None = None,
        dispute_id: str | None = None,
    ) -> list:

        if not query or not query.strip():
            raise ValueError("Search query cannot be empty.")

        # Convert user query into an embedding
        query_embedding = self.embedding_service.embed_query(
            query
        )

        # Retrieve relevant chunks from Qdrant
        results = self.vector_store.search_similar_chunks(
            query_embedding=query_embedding,
            organization_id=organization_id,
            limit=limit,
            document_id=document_id,
            dispute_id=dispute_id,
        )

        return results

    # --------------------------------------------------
    # STEP 9: COMPLETE DOCUMENT PROCESSING WORKFLOW
    # --------------------------------------------------

    def process_document(
        self,
        document_id: str,
        organization_id: str,
    ) -> dict:

        # 1. Retrieve document and extract text
        extracted_documents = self.retrieve_and_extract(
            document_id=document_id,
            organization_id=organization_id,
        )

        # 2. Classify document
        classification = self.classify_document(
            extracted_documents
        )

        document_type = classification["document_type"]

        # 3. Extract metadata for supported document types
        metadata_result = None
        financial_validation = None

        if document_type == "EOB":

            metadata_result = self.extract_metadata(
                extracted_documents=extracted_documents,
                document_type=document_type,
            )

            # 4. Validate financial information
            financial_validation = self.validate_financial_data(
                metadata_result
            )

        # 5. Split extracted text into chunks
        chunks = self.chunk_document(
            extracted_documents
        )

        dispute_ids = {
            chunk.metadata.get("dispute_id")
            for chunk in chunks
        }
        if len(dispute_ids) > 1:
            raise ValueError(
                "A document's chunks contain inconsistent dispute IDs."
            )
        dispute_id = next(iter(dispute_ids), None)

        # 6. Generate embeddings and index in Qdrant
        stored_count = self.index_document(
            chunks=chunks,
            organization_id=organization_id,
            dispute_id=dispute_id,
        )

        # 7. Return consolidated processing result
        return {
            "document_id": document_id,
            "document_type": document_type,
            "classification": classification,
            "metadata": metadata_result,
            "financial_validation": financial_validation,
            "pages_extracted": len(extracted_documents),
            "chunks_generated": len(chunks),
            "vectors_stored": stored_count,
            "rag_indexed": stored_count > 0,
        }

    # --------------------------------------------------
    # CLEANUP
    # --------------------------------------------------

    def close(self):
        self.vector_store.close()
