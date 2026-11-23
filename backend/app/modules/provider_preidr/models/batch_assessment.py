"""SQLAlchemy persistence models for Agent A07: Batching Intelligence."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class BatchAssessmentRecord(Base):
    """
    Append-only record of a batching assessment run under 45 CFR § 149.510(c)(3).
    
    Preserves inputs, LLM proposals, deterministic validation results,
    and reviewer decisions with strict tenant isolation.
    """
    __tablename__ = "a07_batch_assessment"
    __table_args__ = (
        UniqueConstraint("tenant_id", "input_hash", name="uq_a07_assessment_tenant_input"),
        Index("ix_a07_assessment_tenant_created", "tenant_id", "created_at"),
        {"schema": "public"},
    )

    assessment_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    generation_run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    governing_framework: Mapped[str] = mapped_column(String(64), nullable=False)
    claims_evaluated: Mapped[int] = mapped_column(Integer, default=0)
    lines_evaluated: Mapped[int] = mapped_column(Integer, default=0)
    proposed_batches: Mapped[list] = mapped_column(JSONB, nullable=False)
    incompatible_claims: Mapped[list] = mapped_column(JSONB, nullable=False)
    unassigned_line_items: Mapped[list] = mapped_column(JSONB, nullable=False)
    llm_metadata: Mapped[dict] = mapped_column(JSONB, nullable=False)
    calculation_trace: Mapped[list] = mapped_column(JSONB, nullable=False)
    human_review_status: Mapped[str] = mapped_column(String(32), default="PENDING")
    reviewer_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
