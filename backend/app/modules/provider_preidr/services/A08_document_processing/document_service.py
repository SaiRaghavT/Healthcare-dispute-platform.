
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from backend.app.modules.provider_preidr.services.A08_document_processing.validator import (
    DocumentValidator,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.checksum import (
    calculate_sha256,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.storage import (
    LocalDocumentStorage,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.repository import (
    DocumentRepository,
)


class DocumentNotFoundError(Exception):
    pass


class DocumentAccessDeniedError(Exception):
    pass


class DocumentConflictError(Exception):
    pass


class DocumentService:

    def __init__(self):
        self.validator = DocumentValidator()
        self.storage = LocalDocumentStorage()
        self.repository = DocumentRepository()

    def _validate_dispute_access(
        self,
        dispute_id: str,
        organization_id: str,
        uploaded_by: str | None,
    ):
        # Validate dispute ID format
        try:
            dispute_id = str(UUID(str(dispute_id)))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Invalid dispute ID.")

        # Dispute must exist
        if not self.repository.dispute_exists(dispute_id):
            raise DocumentNotFoundError("Dispute not found.")

        # Organization must be an active party
        if not self.repository.is_active_dispute_party(
            dispute_id=dispute_id,
            organization_id=organization_id,
        ):
            raise DocumentAccessDeniedError(
                "Organization is not an active party to this dispute."
            )

        # A configured user is required for dispute-associated uploads
        if not uploaded_by:
            raise DocumentAccessDeniedError(
                "A valid provider user is required."
            )

        # User must be active
        if not self.repository.is_active_user(uploaded_by):
            raise DocumentAccessDeniedError(
                "Provider user is inactive or does not exist."
            )

        # User must belong to the organization
        if not self.repository.has_active_organization_membership(
            uploaded_by=uploaded_by,
            organization_id=organization_id,
        ):
            raise DocumentAccessDeniedError(
                "Provider user is not an active member of this organization."
            )

        return dispute_id

    @staticmethod
    def _duplicate_response(existing_document: dict):
        return {
            "message": "Document already exists",
            "document_id": str(existing_document["document_id"]),
            "duplicate": True,
            "dispute_id": (
                str(existing_document["dispute_id"])
                if existing_document.get("dispute_id")
                else None
            ),
        }

    def _handle_duplicate(
        self,
        existing_document: dict,
        dispute_id: str | None,
    ):
        existing_dispute_id = existing_document.get("dispute_id")

        if existing_dispute_id is not None:
            existing_dispute_id = str(existing_dispute_id)

        if dispute_id is not None:
            if existing_dispute_id is None:
                raise DocumentConflictError(
                    "This document already exists without a dispute association. "
                    "Explicit association is required."
                )

            if existing_dispute_id != dispute_id:
                raise DocumentConflictError(
                    "This document is already associated with another dispute."
                )

        return self._duplicate_response(existing_document)

    def upload_document(
        self,
        organization_id: str,
        document_type: str,
        filename: str,
        file_bytes: bytes,
        uploaded_by: str | None = None,
        dispute_id: str | None = None,
        claim_id: str | None = None,
        metadata: dict | None = None,
    ):
        doc_metadata = dict(metadata or {})
        if claim_id is not None:
            doc_metadata["claim_id"] = str(claim_id)
            doc_metadata["canonical_claim_id"] = str(claim_id)

        # 1. Validate dispute access before storing the file (if dispute_id given)
        if dispute_id is not None:
            dispute_id = self._validate_dispute_access(
                dispute_id=dispute_id,
                organization_id=organization_id,
                uploaded_by=uploaded_by,
            )

        # 2. Validate document
        validation = self.validator.validate(
            filename=filename,
            file_size=len(file_bytes),
            file_bytes=file_bytes,
        )

        # 3. Calculate checksum
        checksum = calculate_sha256(file_bytes)

        # 4. Check for existing document
        existing_document = self.repository.find_by_checksum(
            organization_id=organization_id,
            checksum=checksum,
        )

        if existing_document:
            return self._handle_duplicate(
                existing_document=existing_document,
                dispute_id=dispute_id,
            )

        # 5. Store physical file
        storage_uri = self.storage.save(
            file_bytes=file_bytes,
            extension=validation["extension"],
        )

        try:
            # 6. Save document and version
            document_id = self.repository.create_document_with_version(
                organization_id=organization_id,
                document_type=document_type,
                document_name=filename,
                storage_uri=storage_uri,
                checksum=checksum,
                file_size=len(file_bytes),
                mime_type=validation["mime_type"],
                uploaded_by=uploaded_by,
                dispute_id=dispute_id,
                metadata=doc_metadata,
            )

        except IntegrityError as error:
            # Remove stored file if database rejects insertion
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
                    return self._handle_duplicate(
                        existing_document=existing_document,
                        dispute_id=dispute_id,
                    )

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
            "dispute_id": dispute_id,
            "claim_id": claim_id,
            "validation": validation,
        }

    def list_claim_documents(
        self,
        claim_id: str,
        organization_id: str,
    ) -> list[dict]:
        """List all documents associated with a canonical claim."""
        return self.repository.find_by_claim_id(
            claim_id=claim_id,
            organization_id=organization_id,
        )

    def record_document_intelligence_result(
        self,
        document_id: str,
        organization_id: str,
        result: dict,
    ) -> None:
        """Persist an A09 processing result in the authorized document record."""
        self.repository.append_document_intelligence_result(
            document_id=document_id,
            organization_id=organization_id,
            result=result,
        )

    def get_document(
        self,
        document_id: str,
        organization_id: str,
    ) -> dict | None:
        """Retrieve single document metadata."""
        return self.repository.find_by_id(
            document_id=document_id,
            organization_id=organization_id,
        )
