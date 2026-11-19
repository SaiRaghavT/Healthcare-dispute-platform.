"""Pydantic v2 schemas for Agent A08: Document Intake.

Adheres to the Provider Pre-IDR 15-Agent Architecture handoff contract.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DocumentCategory(str, Enum):
    """Authoritative document categories recognized by the platform."""
    CLINICAL_RECORD = "CLINICAL_RECORD"
    PRIOR_AUTHORIZATION = "PRIOR_AUTHORIZATION"
    EOB_REMITTANCE = "EOB_REMITTANCE"
    DENIAL_LETTER = "DENIAL_LETTER"
    APPEAL_RESPONSE = "APPEAL_RESPONSE"
    CONTRACT_DOCUMENT = "CONTRACT_DOCUMENT"
    MEDICAL_NECESSITY = "MEDICAL_NECESSITY"
    ADDITIONAL_SUPPORTING_EVIDENCE = "ADDITIONAL_SUPPORTING_EVIDENCE"
    CASE_PACKET = "CASE_PACKET"
    OTHER = "OTHER"


class A08DocumentRecord(BaseModel):
    """Immutable record of an ingested supporting document."""
    model_config = ConfigDict(extra="ignore", frozen=True)

    document_id: UUID
    organization_id: UUID
    claim_id: UUID | None = None
    dispute_id: UUID | None = None
    document_type: str
    document_name: str
    mime_type: str
    storage_uri: str
    content_sha256: str
    file_size_bytes: int = 0
    uploaded_by: UUID | None = None
    created_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)
    is_duplicate: bool = False


class A08DocumentUploadInput(BaseModel):
    """Input payload for ingesting a document associated with a canonical claim."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: UUID
    document_category: DocumentCategory = DocumentCategory.CLINICAL_RECORD
    filename: str
    file_bytes: bytes
    uploaded_by: UUID | None = None
    notes: str | None = None


class A08IntakeOutput(BaseModel):
    """Handoff contract emitted by A08 to downstream agents (A09, A10, A15)."""
    model_config = ConfigDict(extra="ignore", frozen=True)

    agent_id: str = "A08_DOCUMENT_INTAKE"
    claim_id: UUID | None = None
    organization_id: UUID
    documents: list[A08DocumentRecord]
    total_count: int
    executed_at: datetime
    status: str = "COMPLETED"
