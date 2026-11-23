"""Pydantic v2 schemas for Agent A09: Document Intelligence.

Adheres to the Provider Pre-IDR 15-Agent Architecture handoff contract.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ExtractedEntity(BaseModel):
    """Structured entity extracted from a document page with citation provenance."""
    model_config = ConfigDict(extra="ignore", frozen=True)

    field_name: str
    extracted_value: str
    confidence: Decimal = Field(default=Decimal("1.0"), ge=0, le=1)
    page_number: int = Field(default=1, ge=1)
    bounding_box: list[float] | None = None
    source_context: str | None = None


class DocumentIntelligenceResult(BaseModel):
    """Complete extraction and classification result for a single document."""
    model_config = ConfigDict(extra="ignore", frozen=True)

    document_id: UUID
    claim_id: UUID | None = None
    classification: str
    classification_confidence: Decimal = Field(default=Decimal("1.0"), ge=0, le=1)
    extracted_entities: list[ExtractedEntity] = Field(default_factory=list)
    financial_validation: dict[str, Any] | None = None
    page_count: int = 1
    ocr_preview: str = ""
    indexed_chunk_count: int = 0
    processing_status: str = "COMPLETED"
    processing_warnings: list[str] = Field(default_factory=list)
    processed_at: datetime


class ClaimDocumentIntelligenceOutput(BaseModel):
    """Aggregated A09 handoff contract for a canonical claim emitted to A10."""
    model_config = ConfigDict(extra="ignore", frozen=True)

    agent_id: str = "A09_DOCUMENT_INTELLIGENCE"
    claim_id: UUID
    organization_id: UUID
    documents: list[DocumentIntelligenceResult] = Field(default_factory=list)
    total_documents_processed: int = 0
    status: str = "COMPLETED"
    executed_at: datetime
