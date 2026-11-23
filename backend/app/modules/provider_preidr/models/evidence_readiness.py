"""Persistence model for human review decisions made by A10."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class EvidenceReadinessReview(Base):
    """Append-only reviewer decision tied to an A10 assessment finding."""

    __tablename__ = "evidence_readiness_review"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('SATISFIED', 'MISSING', 'INCOMPLETE', 'UNREADABLE')",
            name="chk_evidence_review_decision",
        ),
        CheckConstraint(
            "automated_status = 'REQUIRES_REVIEW'",
            name="chk_evidence_review_automated_status",
        ),
        CheckConstraint(
            "stage IN ('INITIATION', 'ENTITY_SELECTION', 'OFFER_SUBMISSION', 'GENERAL')",
            name="chk_evidence_review_stage",
        ),
        CheckConstraint(
            "length(requirement_code) BETWEEN 1 AND 100",
            name="chk_evidence_review_requirement_code",
        ),
        CheckConstraint(
            "review_notes IS NULL OR length(review_notes) <= 2000",
            name="chk_evidence_review_notes_length",
        ),
        UniqueConstraint(
            "assessment_id",
            "requirement_code",
            name="uq_evidence_review_assessment_requirement",
        ),
        Index(
            "idx_evidence_review_org_dispute_time",
            "organization_id",
            "dispute_id",
            "reviewed_at",
        ),
        Index("idx_evidence_review_assessment", "assessment_id"),
        {"schema": "public"},
    )

    review_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    assessment_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"),
        nullable=False,
    )
    dispute_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("public.dispute_case.dispute_id", ondelete="RESTRICT"),
        nullable=False,
    )
    reviewer_user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("public.app_user.user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    checklist_version: Mapped[str] = mapped_column(String(32), nullable=False)
    requirement_code: Mapped[str] = mapped_column(String(100), nullable=False)
    automated_status: Mapped[str] = mapped_column(String(32), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    source_references: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
    )
    review_notes: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
