"""Append-only A06 evaluation snapshots."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class DeadlineAssessment(Base):
    __tablename__ = "a06_deadline_assessment"
    __table_args__ = (
        UniqueConstraint("canonical_claim_id", "input_hash", name="uq_a06_assessment_input"),
        Index("ix_a06_assessment_claim_created", "canonical_claim_id", "created_at"),
        {"schema": "public"},
    )

    assessment_id: Mapped[UUID] = mapped_column(primary_key=True)
    canonical_claim_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.canonical_claim.canonical_claim_id", ondelete="RESTRICT")
    )
    recorded_by: Mapped[UUID] = mapped_column(
        ForeignKey("public.app_user.user_id", ondelete="RESTRICT")
    )
    input_hash: Mapped[str] = mapped_column(String(64))
    inputs: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())



class DeadlineEvent(Base):
    __tablename__ = "a06_deadline_event"
    __table_args__ = (
        UniqueConstraint("canonical_claim_id", "scope_key", "event_type", "prior_dispute_key", name="uq_a06_event_scope"),
        {"schema": "public"},
    )

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    canonical_claim_id: Mapped[UUID] = mapped_column(
        ForeignKey("public.canonical_claim.canonical_claim_id", ondelete="RESTRICT")
    )
    scope_key: Mapped[str] = mapped_column(String(36))
    event_type: Mapped[str] = mapped_column(String(40))
    event_date: Mapped[date] = mapped_column(Date)
    document_id: Mapped[UUID]
    document_version: Mapped[int]
    document_sha256: Mapped[str] = mapped_column(String(64))
    source_reference: Mapped[str] = mapped_column(String(256))
    prior_dispute_facts: Mapped[dict | None] = mapped_column(JSONB)
    relief_facts: Mapped[dict | None] = mapped_column(JSONB)
    prior_dispute_key: Mapped[str] = mapped_column(String(256), server_default="")
    recorded_by: Mapped[UUID] = mapped_column(
        ForeignKey("public.app_user.user_id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
