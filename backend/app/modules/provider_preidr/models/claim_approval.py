"""Append-only A01 human approval decisions for staged claims."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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


class ClaimApprovalDecision(Base):
    __tablename__ = "claim_approval_decision"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('APPROVED', 'REJECTED', 'RETURNED_FOR_CORRECTION')",
            name="chk_claim_approval_decision",
        ),
        CheckConstraint(
            "(decision = 'APPROVED' AND canonical_dispute_claim_id IS NOT NULL "
            "AND canonical_dispute_id IS NOT NULL) OR "
            "(decision <> 'APPROVED' AND canonical_dispute_claim_id IS NULL "
            "AND canonical_dispute_id IS NULL)",
            name="chk_claim_approval_canonical_link",
        ),
        ForeignKeyConstraint(
            ["intake_id", "provider_organization_id"],
            ["public.claim_intake.intake_id", "public.claim_intake.provider_organization_id"],
            name="fk_claim_approval_intake_provider",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["canonical_dispute_claim_id", "canonical_dispute_id"],
            ["public.dispute_claim.dispute_claim_id", "public.dispute_claim.dispute_id"],
            name="fk_claim_approval_canonical_claim",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["provider_organization_id"],
            ["public.organization.organization_id"],
            name="fk_claim_approval_provider",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["approver_user_id"],
            ["public.app_user.user_id"],
            name="fk_claim_approval_approver",
            ondelete="RESTRICT",
        ),
        Index("idx_claim_approval_intake_time", "intake_id", "decision_at"),
        Index("idx_claim_approval_provider_time", "provider_organization_id", "decision_at"),
        Index(
            "uq_claim_approval_approved_intake",
            "intake_id",
            unique=True,
            postgresql_where=text("decision = 'APPROVED'"),
        ),
        {"schema": "public"},
    )

    approval_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    intake_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    canonical_dispute_claim_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    canonical_dispute_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    provider_organization_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    approver_user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    decision_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    comments: Mapped[str | None] = mapped_column(Text)
    audit_metadata: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
