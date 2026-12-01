"""Agent A08: Document Intake Agent.

Receives, validates, registers, and associates provider supporting documents
with canonical claims. Emits standardized A08 handoff records for A09, A10, and A15.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from backend.app.modules.provider_preidr.agents.a08_document_intake.schemas import (
    A08DocumentRecord,
    A08IntakeOutput,
    DocumentCategory,
)
from backend.app.modules.provider_preidr.services.A08_document_processing.document_service import (
    DocumentService,
)


class DocumentIntakeAgent:
    """Agent A08 orchestrator for document intake."""

    def __init__(self, service: DocumentService | None = None) -> None:
        self.service = service or DocumentService()

    def ingest_document(
        self,
        *,
        organization_id: UUID,
        claim_id: UUID | None = None,
        dispute_id: UUID | None = None,
        filename: str,
        file_bytes: bytes,
        document_category: DocumentCategory | str = DocumentCategory.CLINICAL_RECORD,
        uploaded_by: UUID | None = None,
        notes: str | None = None,
    ) -> A08DocumentRecord:
        """Ingest a single document and associate it with a canonical claim or dispute."""
        category_str = (
            document_category.value
            if isinstance(document_category, DocumentCategory)
            else str(document_category)
        )

        metadata: dict[str, Any] = {"notes": notes} if notes else {}
        if claim_id:
            metadata["claim_id"] = str(claim_id)
            metadata["canonical_claim_id"] = str(claim_id)

        result = self.service.upload_document(
            organization_id=str(organization_id),
            document_type=category_str,
            filename=filename,
            file_bytes=file_bytes,
            uploaded_by=str(uploaded_by) if uploaded_by else None,
            dispute_id=str(dispute_id) if dispute_id else None,
            claim_id=str(claim_id) if claim_id else None,
            metadata=metadata,
        )

        is_dup = bool(result.get("duplicate", False))
        doc_id = UUID(str(result["document_id"]))

        # Retrieve full record if it already existed, or build from upload result
        doc_record = self.service.get_document(str(doc_id), str(organization_id))
        rec_doc_name = (doc_record.get("document_name") if doc_record else None) or result.get("document_name") or filename
        rec_mime = (doc_record.get("mime_type") if doc_record else None) or result.get("validation", {}).get("mime_type") or "application/octet-stream"
        rec_uri = (doc_record.get("storage_uri") if doc_record else None) or result.get("storage_uri", "")
        rec_checksum = (doc_record.get("content_sha256") if doc_record else None) or result.get("checksum", "")
        rec_created = (doc_record.get("created_at") if doc_record else None) or datetime.now(timezone.utc)
        rec_meta = (doc_record.get("metadata") or {}) if doc_record else metadata
        rec_type = (doc_record.get("document_type") if doc_record else None) or category_str
        rec_uploader = doc_record.get("uploaded_by") if doc_record else uploaded_by

        return A08DocumentRecord(
            document_id=doc_id,
            organization_id=organization_id,
            claim_id=claim_id,
            dispute_id=dispute_id,
            document_type=rec_type,
            document_name=rec_doc_name,
            mime_type=rec_mime,
            storage_uri=rec_uri,
            content_sha256=rec_checksum,
            file_size_bytes=len(file_bytes),
            uploaded_by=UUID(str(rec_uploader)) if rec_uploader else None,
            created_at=rec_created,
            metadata=rec_meta,
            is_duplicate=is_dup,
        )

    def get_document(
        self,
        *,
        document_id: UUID,
        organization_id: UUID,
    ) -> A08DocumentRecord | None:
        """Fetch single document record by ID within organization scope."""
        d = self.service.get_document(str(document_id), str(organization_id))
        if not d:
            return None
        m = d.get("metadata") or {}
        raw_cid = m.get("claim_id") or m.get("canonical_claim_id")
        return A08DocumentRecord(
            document_id=UUID(str(d["document_id"])),
            organization_id=UUID(str(d["organization_id"])),
            claim_id=UUID(str(raw_cid)) if raw_cid else None,
            dispute_id=UUID(str(d["dispute_id"])) if d.get("dispute_id") else None,
            document_type=d.get("document_type", "OTHER"),
            document_name=d.get("document_name", "unnamed"),
            mime_type=d.get("mime_type", "application/octet-stream"),
            storage_uri=d.get("storage_uri", ""),
            content_sha256=d.get("content_sha256", ""),
            file_size_bytes=m.get("file_size_bytes", 0),
            uploaded_by=UUID(str(d["uploaded_by"])) if d.get("uploaded_by") else None,
            created_at=d.get("created_at") or datetime.now(timezone.utc),
            metadata=m,
            is_duplicate=False,
        )

    def get_dispute_documents(
        self,
        *,
        dispute_id: UUID,
        organization_id: UUID,
    ) -> list[A08DocumentRecord]:
        """Fetch all documents associated with a dispute."""
        raw_docs = self.service.list_dispute_documents(
            dispute_id=str(dispute_id),
            organization_id=str(organization_id),
        )
        records: list[A08DocumentRecord] = []
        for d in raw_docs:
            m = d.get("metadata") or {}
            raw_cid = m.get("claim_id") or m.get("canonical_claim_id")
            records.append(
                A08DocumentRecord(
                    document_id=UUID(str(d["document_id"])),
                    organization_id=UUID(str(d["organization_id"])),
                    claim_id=UUID(str(raw_cid)) if raw_cid else None,
                    dispute_id=dispute_id,
                    document_type=d.get("document_type", "OTHER"),
                    document_name=d.get("document_name", "unnamed"),
                    mime_type=d.get("mime_type", "application/octet-stream"),
                    storage_uri=d.get("storage_uri", ""),
                    content_sha256=d.get("content_sha256", ""),
                    file_size_bytes=m.get("file_size_bytes", 0),
                    uploaded_by=UUID(str(d["uploaded_by"])) if d.get("uploaded_by") else None,
                    created_at=d.get("created_at") or datetime.now(timezone.utc),
                    metadata=m,
                    is_duplicate=False,
                )
            )
        return records

    def get_document_versions(
        self,
        *,
        document_id: UUID,
        organization_id: UUID,
    ) -> list[dict]:
        """Fetch version history for a document."""
        return self.service.get_document_versions(
            document_id=str(document_id),
            organization_id=str(organization_id),
        )

    def get_claim_documents(
        self,
        *,
        claim_id: UUID,
        organization_id: UUID,
    ) -> A08IntakeOutput:
        """Fetch all documents associated with a canonical claim."""
        raw_docs = self.service.list_claim_documents(
            claim_id=str(claim_id),
            organization_id=str(organization_id),
        )

        records: list[A08DocumentRecord] = []
        for d in raw_docs:
            records.append(
                A08DocumentRecord(
                    document_id=UUID(str(d["document_id"])),
                    organization_id=UUID(str(d["organization_id"])),
                    claim_id=claim_id,
                    dispute_id=UUID(str(d["dispute_id"])) if d.get("dispute_id") else None,
                    document_type=d.get("document_type", "OTHER"),
                    document_name=d.get("document_name", "unnamed"),
                    mime_type=d.get("mime_type", "application/octet-stream"),
                    storage_uri=d.get("storage_uri", ""),
                    content_sha256=d.get("content_sha256", ""),
                    file_size_bytes=0,
                    uploaded_by=UUID(str(d["uploaded_by"])) if d.get("uploaded_by") else None,
                    created_at=d.get("created_at") or datetime.now(timezone.utc),
                    metadata=d.get("metadata") or {},
                    is_duplicate=False,
                )
            )

        return A08IntakeOutput(
            claim_id=claim_id,
            organization_id=organization_id,
            documents=records,
            total_count=len(records),
            executed_at=datetime.now(timezone.utc),
            status="COMPLETED",
        )


def run_a08_document_intake(
    *,
    organization_id: UUID,
    claim_id: UUID | None = None,
    dispute_id: UUID | None = None,
    filename: str,
    file_bytes: bytes,
    document_category: DocumentCategory | str = DocumentCategory.CLINICAL_RECORD,
    uploaded_by: UUID | None = None,
    notes: str | None = None,
    service: DocumentService | None = None,
) -> A08DocumentRecord:
    """Convenience runner for Agent A08 document ingestion."""
    agent = DocumentIntakeAgent(service=service)
    return agent.ingest_document(
        organization_id=organization_id,
        claim_id=claim_id,
        dispute_id=dispute_id,
        filename=filename,
        file_bytes=file_bytes,
        document_category=document_category,
        uploaded_by=uploaded_by,
        notes=notes,
    )


def a08_intake_node(
    state: dict[str, Any],
    service: DocumentService | None = None,
) -> dict[str, Any]:
    """LangGraph node callable for A08 Document Intake."""
    claim_id_raw = state.get("claim_id")
    org_id_raw = state.get("organization_id")
    pending_docs = state.get("pending_documents", [])

    if not org_id_raw:
        return state

    org_id = UUID(str(org_id_raw))
    claim_id = UUID(str(claim_id_raw)) if claim_id_raw else None
    agent = DocumentIntakeAgent(service=service)

    ingested: list[dict[str, Any]] = []
    for doc_input in pending_docs:
        record = agent.ingest_document(
            organization_id=org_id,
            claim_id=claim_id,
            filename=doc_input["filename"],
            file_bytes=doc_input["file_bytes"],
            document_category=doc_input.get("document_category", DocumentCategory.CLINICAL_RECORD),
            uploaded_by=UUID(str(doc_input["uploaded_by"])) if doc_input.get("uploaded_by") else None,
            notes=doc_input.get("notes"),
        )
        ingested.append(record.model_dump(mode="json"))

    output = agent.get_claim_documents(claim_id=claim_id, organization_id=org_id) if claim_id else None
    state["a08_documents"] = [d.model_dump(mode="json") for d in output.documents] if output else ingested
    state["a08_status"] = "COMPLETED"
    return state
