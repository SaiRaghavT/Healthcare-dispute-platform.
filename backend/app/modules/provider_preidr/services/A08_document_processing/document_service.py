from datetime import datetime, timezone
from pathlib import Path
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

    def __init__(self, repository: DocumentRepository | None = None, storage: LocalDocumentStorage | None = None):
        self.validator = DocumentValidator()
        self.storage = storage or LocalDocumentStorage()
        self.repository = repository or DocumentRepository()

    def _validate_dispute_access(
        self,
        dispute_id: str,
        organization_id: str,
        uploaded_by: str | None,
    ) -> str:
        # Validate dispute ID format
        try:
            clean_dispute_id = str(UUID(str(dispute_id)))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Invalid dispute ID format.")

        # Dispute must exist
        if not self.repository.dispute_exists(clean_dispute_id):
            raise DocumentNotFoundError("Dispute not found.")

        # Organization must be an active party
        if not self.repository.is_active_dispute_party(
            dispute_id=clean_dispute_id,
            organization_id=organization_id,
        ):
            raise DocumentAccessDeniedError(
                "Organization is not an active party to this dispute."
            )

        # A configured user is required for dispute-associated uploads
        if uploaded_by:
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

        return clean_dispute_id

    def _validate_claim_access(
        self,
        claim_id: str,
        organization_id: str,
    ) -> tuple[str, dict]:
        """Validate canonical claim existence and organization ownership."""
        try:
            clean_claim_id = str(UUID(str(claim_id)))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Invalid claim ID format.")

        claim_record = self.repository.validate_canonical_claim_ownership(
            claim_id=clean_claim_id,
            organization_id=organization_id,
        )

        if not claim_record:
            if self.repository.claim_exists_for_any_org(clean_claim_id):
                raise DocumentAccessDeniedError("Claim belongs to another provider organization.")
            raise DocumentNotFoundError(f"Canonical claim {clean_claim_id} not found.")

        return clean_claim_id, claim_record

    @staticmethod
    def _duplicate_response(
        existing_document: dict,
        checksum: str | None = None,
        claim_id: str | None = None,
        dispute_id: str | None = None,
        validation: dict | None = None,
    ) -> dict:
        existing_meta = dict(existing_document.get("metadata") or {})
        resolved_claim_id = existing_meta.get("claim_id") or existing_meta.get("canonical_claim_id") or claim_id
        resolved_dispute_id = (
            str(existing_document["dispute_id"])
            if existing_document.get("dispute_id")
            else dispute_id
        )
        return {
            "message": "Document already exists",
            "document_id": str(existing_document["document_id"]),
            "duplicate": True,
            "checksum": existing_document.get("content_sha256") or checksum,
            "storage_uri": existing_document.get("storage_uri", ""),
            "dispute_id": resolved_dispute_id,
            "claim_id": resolved_claim_id,
            "document_name": existing_document.get("document_name", ""),
            "document_type": existing_document.get("document_type", ""),
            "created_at": existing_document.get("created_at"),
            "validation": validation or {
                "filename": existing_document.get("document_name", ""),
                "extension": Path(existing_document.get("document_name", "")).suffix.lower(),
                "mime_type": existing_document.get("mime_type", "application/octet-stream"),
                "valid": True,
            },
        }

    def _handle_duplicate(
        self,
        existing_document: dict,
        dispute_id: str | None = None,
        claim_id: str | None = None,
        checksum: str | None = None,
        validation: dict | None = None,
    ) -> dict:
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

        existing_meta = existing_document.get("metadata") or {}
        existing_claim_id = existing_meta.get("claim_id") or existing_meta.get("canonical_claim_id")
        if existing_dispute_id != dispute_id or (str(existing_claim_id) if existing_claim_id else None) != claim_id:
            raise DocumentConflictError(
                "This document already exists with a different claim or dispute association."
            )

        return self._duplicate_response(
            existing_document=existing_document,
            checksum=checksum,
            claim_id=claim_id,
            dispute_id=dispute_id,
            validation=validation,
        )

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
    ) -> dict:
        doc_metadata = dict(metadata or {})
        for key in ("claim_id", "canonical_claim_id", "canonical_claim_version"):
            doc_metadata.pop(key, None)

        # 1. Validate file format and constraints
        validation = self.validator.validate(
            filename=filename,
            file_size=len(file_bytes),
            file_bytes=file_bytes,
        )

        # 2. Validate canonical claim ownership before writing file to storage
        if claim_id is not None and str(claim_id).strip():
            claim_id, claim_record = self._validate_claim_access(
                claim_id=str(claim_id).strip(),
                organization_id=organization_id,
            )
            doc_metadata["claim_id"] = str(claim_id)
            doc_metadata["canonical_claim_id"] = str(claim_id)
            if claim_record.get("registration_version") is not None:
                doc_metadata["canonical_claim_version"] = claim_record["registration_version"]

        # 3. Validate dispute access before storing the file
        if dispute_id is not None and str(dispute_id).strip():
            dispute_id = self._validate_dispute_access(
                dispute_id=str(dispute_id).strip(),
                organization_id=organization_id,
                uploaded_by=uploaded_by,
            )
            if claim_id is not None:
                scope = self.repository.find_claim_scope(claim_id, organization_id)
                if scope is None or str(scope.linked_dispute_id) != dispute_id:
                    raise DocumentConflictError("The canonical claim is not linked to this dispute.")
                doc_metadata["canonical_claim_version"] = scope.registration_version

        # 4. Calculate SHA-256 checksum from original bytes
        checksum = calculate_sha256(file_bytes)

        # 5. Check for duplicate document within the organization
        existing_document = self.repository.find_by_checksum(
            organization_id=organization_id,
            checksum=checksum,
        )

        if existing_document:
            return self._handle_duplicate(
                existing_document=existing_document,
                dispute_id=dispute_id,
                claim_id=claim_id,
                checksum=checksum,
                validation=validation,
            )

        # 6. Store physical file in safe storage
        storage_uri = self.storage.save(
            file_bytes=file_bytes,
            extension=validation["extension"],
        )

        try:
            # 7. Persist document and its initial version in the database
            document_id = self.repository.create_document_with_version(
                organization_id=organization_id,
                document_type=document_type,
                document_name=validation["filename"],
                storage_uri=storage_uri,
                checksum=checksum,
                file_size=len(file_bytes),
                mime_type=validation["mime_type"],
                uploaded_by=uploaded_by,
                dispute_id=dispute_id,
                metadata=doc_metadata,
            )
        except IntegrityError as error:
            # Clean up stored file on database error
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
                        claim_id=claim_id,
                        checksum=checksum,
                        validation=validation,
                    )

            raise
        except Exception:
            self.storage.delete(storage_uri)
            raise

        # 8. Return standardized successful upload record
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

    def remove_claim_document(
        self, *, claim_id: UUID, document_id: UUID, organization_id: UUID, user_id: UUID,
    ) -> bool:
        self._validate_claim_access(claim_id=str(claim_id), organization_id=str(organization_id))
        return self.repository.remove_claim_document(
            claim_id=claim_id, document_id=document_id, organization_id=organization_id, user_id=user_id,
        )

    def list_claim_documents(
        self,
        claim_id: str,
        organization_id: str,
    ) -> list[dict]:
        """List all documents associated with a canonical claim."""
        self._validate_claim_access(claim_id=claim_id, organization_id=organization_id)
        return self.repository.find_by_claim_id(
            claim_id=claim_id,
            organization_id=organization_id,
        )

    def list_dispute_documents(
        self,
        dispute_id: str,
        organization_id: str,
    ) -> list[dict]:
        """List all documents associated with a dispute."""
        self._validate_dispute_access(dispute_id=dispute_id, organization_id=organization_id, uploaded_by=None)
        return self.repository.find_by_dispute_id(
            dispute_id=dispute_id,
            organization_id=organization_id,
        )

    def list_organization_documents(
        self,
        organization_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        """List documents owned by the organization."""
        return self.repository.list_documents_by_organization(
            organization_id=organization_id,
            limit=limit,
            offset=offset,
        )

    def get_document(
        self,
        document_id: str,
        organization_id: str,
    ) -> dict | None:
        """Retrieve single document metadata."""
        doc = self.repository.find_by_id(
            document_id=document_id,
            organization_id=organization_id,
        )
        if not doc and self.repository.document_exists_for_any_org(document_id):
            raise DocumentAccessDeniedError("Document belongs to another organization.")
        return doc

    def get_document_versions(
        self,
        document_id: str,
        organization_id: str,
    ) -> list[dict]:
        """Retrieve document version history."""
        doc = self.get_document(document_id=document_id, organization_id=organization_id)
        if not doc:
            raise DocumentNotFoundError(f"Document {document_id} not found.")
        return self.repository.find_versions_by_document_id(
            document_id=document_id,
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
