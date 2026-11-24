"""SQLAlchemy persistence models for Agent A04: CARC/RARC Intelligence.

Persists interpreted remittance adjustment reason codes (CARCs) and
remark codes (RARCs), downcoding detections, and synthesized clinical rebuttals
with strict tenant isolation, deduplication, and historical versioning.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class CarcRarcAssessmentRecord(Base):
    """
    Append-only record of a CARC/RARC code interpretation and rebuttal assessment.
    
    Preserves:
    - Claim and line-level code interpretations
    - Downcoding and denial categorization
    - Synthesized clinical/statutory rebuttals and arguments
    - Provenance, catalog version, and evaluation timestamp
    - Strict tenant isolation through provider_organization_id
    """

    __tablename__ = "carc_rarc_assessments"
    __table_args__ = (
        UniqueConstraint(
            "provider_organization_id",
            "claim_id",
            "input_hash",
            name="uq_a04_assessment_tenant_claim_input",
        ),
        Index("ix_a04_assessment_tenant_claim", "provider_organization_id", "claim_id"),
        Index("ix_a04_assessment_tenant_created", "provider_organization_id", "created_at"),
        {"schema": "public"},
    )

    assessment_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    provider_organization_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    claim_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    claim_version: Mapped[int] = mapped_column(nullable=False, server_default=text("1"))
    
    # Core Findings
    is_downcoded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    overall_denial_category: Mapped[str] = mapped_column(String(64), nullable=False)
    primary_disallowance_reason: Mapped[str] = mapped_column(Text, nullable=False)
    
    # Code Lists and Detailed Interpretations
    carc_codes: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    rarc_codes: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    claim_level_codes: Mapped[List[Dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    line_level_codes: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    
    # Rebuttal & Arguments
    clinical_rebuttal: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_dispute_arguments: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    
    # Provenance and Metadata
    rule_or_model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    llm_enhanced: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, server_default=text("0.95"))
    source_artifacts: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    raw_input: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    
    # Audit Timestamp
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
