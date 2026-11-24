"""SQLAlchemy persistence models for Agent A05: Federal IDR Eligibility Engine.

Persists deterministic statutory eligibility determinations under 45 CFR § 149,
evaluated facts, unresolved/missing facts, applicable regulatory regimes,
and administrative fees with strict tenant isolation and historical versioning.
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


class IdrEligibilityDeterminationRecord(Base):
    """
    Append-only record of an A05 Federal IDR statutory eligibility determination.
    
    Preserves:
    - Determination outcome (is_eligible, status)
    - Statutory regime (Federal NSA vs. Specified State Law vs. Excluded)
    - Service category and verified coverage classification
    - Evaluated facts and unresolved/missing mandatory evidence
    - Statutory citations and exclusion reasons
    - Applicable rule version and statutory fee calculation
    - Strict tenant isolation through provider_organization_id
    """

    __tablename__ = "idr_eligibility_determinations"
    __table_args__ = (
        UniqueConstraint(
            "provider_organization_id",
            "claim_id",
            "input_hash",
            name="uq_a05_determination_tenant_claim_input",
        ),
        Index("ix_a05_determination_tenant_claim", "provider_organization_id", "claim_id"),
        Index("ix_a05_determination_tenant_created", "provider_organization_id", "created_at"),
        {"schema": "public"},
    )

    determination_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    provider_organization_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    claim_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    claim_version: Mapped[int] = mapped_column(nullable=False, server_default=text("1"))
    
    # Statutory Determination Outcome
    is_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    statutory_regime: Mapped[str] = mapped_column(String(64), nullable=False)
    service_type: Mapped[str] = mapped_column(String(64), nullable=False)
    coverage_type: Mapped[str] = mapped_column(String(64), nullable=False)
    federal_admin_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=text("15.00"))
    state_specified_process_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    
    # Statutory Rationales and Evidentiary Checklists
    eligibility_rationale: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    exclusion_reasons: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    missing_evidence_required: Mapped[List[str]] = mapped_column(JSONB, nullable=False)
    
    # Evaluated Facts vs Unresolved Facts
    evaluated_facts: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    unresolved_facts: Mapped[List[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    
    # Fee Estimates and Provenance
    estimated_entity_fee_range: Mapped[Dict[str, str]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    rule_version: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, server_default=text("1.00"))
    raw_input: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False)
    
    # Audit Timestamp
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
