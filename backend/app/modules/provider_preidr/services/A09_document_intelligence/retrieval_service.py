from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
    DocumentRepository,
)

from backend.app.modules.provider_preidr.services.A08_document_processing.storage import (
    LocalDocumentStorage,
)


class DocumentRetrievalService:

    def __init__(self):
        self.repository = DocumentRepository()
        self.storage = LocalDocumentStorage()

    def retrieve_document(
        self,
        document_id: str,
        organization_id: str,
    ) -> dict:

        # Step 1: Retrieve document metadata
        document = self.repository.find_by_id(
            document_id=document_id,
            organization_id=organization_id,
        )

        if not document:
            raise ValueError("Document not found or access denied.")

        # Step 2: Retrieve the original file
        file_bytes = self.storage.read(
            storage_key=document["storage_uri"]
        )

        # Step 3: Return document and metadata
        return {
            "document_id": str(document["document_id"]),
            "organization_id": str(document["organization_id"]),
            "dispute_id": (
                str(document["dispute_id"])
                if document.get("dispute_id") is not None
                else None
            ),
            "filename": document["document_name"],
            "mime_type": document["mime_type"],
            "checksum": document["content_sha256"],
            "file_bytes": file_bytes,
        }
