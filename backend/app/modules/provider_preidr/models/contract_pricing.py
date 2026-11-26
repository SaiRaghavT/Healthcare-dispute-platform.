"""Persistence for A11 contract-pricing candidates awaiting human review."""

from __future__ import annotations

from datetime import datetime
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.core.base import Base


class ContractPricingCandidateRecord(Base):
    """Source candidate snapshot with a mutable human-review lifecycle."""

    __tablename__ = "a11_contract_pricing_candidate"
    __table_args__ = (
        CheckConstraint(
            "review_status IN ('PENDING_REVIEW', 'VERIFIED', 'REJECTED', 'STALE')",
            name="chk_a11_candidate_review_status",
        ),
        CheckConstraint(
            "source_document_hash ~ '^[a-fA-F0-9]{64}$'",
            name="chk_a11_candidate_source_hash",
        ),
        CheckConstraint(
            "(benchmark_id IS NULL) = (benchmark_version IS NULL)",
            name="chk_a11_candidate_benchmark_reference_pair",
        ),
        ForeignKeyConstraint(
            ["benchmark_id", "benchmark_version"],
            ["public.contractual_benchmark.benchmark_id", "public.contractual_benchmark.benchmark_version"],
            name="fk_a11_candidate_verified_benchmark",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "organization_id",
            "dispute_id",
            "candidate_fingerprint",
            name="uq_a11_candidate_scope_fingerprint",
        ),
        Index(
            "idx_a11_candidate_review_queue",
            "organization_id",
            "dispute_id",
            "review_status",
            "created_at",
        ),
        {"schema": "public"},
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.organization.organization_id", ondelete="RESTRICT"),
        nullable=False,
    )
    dispute_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.dispute_case.dispute_id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_document_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_data: Mapped[dict] = mapped_column(JSONB, nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'PENDING_REVIEW'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.app_user.user_id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    benchmark_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    benchmark_version: Mapped[int | None] = mapped_column(Integer)
