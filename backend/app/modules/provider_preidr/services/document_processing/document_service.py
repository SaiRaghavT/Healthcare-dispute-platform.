from sqlalchemy.exc import IntegrityError

from backend.app.modules.provider_preidr.services.document_processing.validator import (
    DocumentValidator,
)
from backend.app.modules.provider_preidr.services.document_processing.checksum import (
    calculate_sha256,
)
from backend.app.modules.provider_preidr.services.document_processing.storage import (
    LocalDocumentStorage,
)
from backend.app.modules.provider_preidr.services.document_processing.repository import (
    DocumentRepository,
)


class DocumentService:

    def __init__(self):
        self.validator = DocumentValidator()
        self.storage = LocalDocumentStorage()
        self.repository = DocumentRepository()

    def upload_document(
        self,
        organization_id: str,
        document_type: str,
        filename: str,
        file_bytes: bytes,
        uploaded_by: str | None = None,
    ):

        # 1. Validate document
        validation = self.validator.validate(
            filename=filename,
            file_size=len(file_bytes),
            file_bytes=file_bytes,
        )

        # 2. Calculate checksum
        checksum = calculate_sha256(file_bytes)

        # 3. Check for existing document
        existing_document = self.repository.find_by_checksum(
            organization_id=organization_id,
            checksum=checksum,
        )

        if existing_document:
            return {
                "message": "Document already exists",
                "document_id": str(existing_document["document_id"]),
                "duplicate": True,
            }

        # 4. Store physical file
        storage_uri = self.storage.save(
            file_bytes=file_bytes,
            extension=validation["extension"],
        )

        try:
            # 5. Save document and version
            document_id = self.repository.create_document_with_version(
                organization_id=organization_id,
                document_type=document_type,
                document_name=filename,
                storage_uri=storage_uri,
                checksum=checksum,
                file_size=len(file_bytes),
                mime_type=validation["mime_type"],
                uploaded_by=uploaded_by,
            )

        except IntegrityError as error:
            # 6. Remove file if database rejects the insert
            self.storage.delete(storage_uri)

            constraint_name = getattr(
                getattr(error.orig, "diag", None),
                "constraint_name",
                None,
            )

            if constraint_name == "uq_document_org_checksum":
                existing_document = self.repository.find_by_checksum(
                    organization_id=organization_id,
                    checksum=checksum,
                )

                if existing_document:
                    return {
                        "message": "Document already exists",
                        "document_id": str(existing_document["document_id"]),
                        "duplicate": True,
                    }

            raise

        except Exception:
            self.storage.delete(storage_uri)
            raise

        # 7. Return successful upload
        return {
            "message": "Document uploaded successfully",
            "document_id": document_id,
            "duplicate": False,
            "checksum": checksum,
            "storage_uri": storage_uri,
            "validation": validation,
        }