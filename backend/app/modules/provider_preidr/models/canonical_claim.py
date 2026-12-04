"""Dispute-independent, immutable A01 registrations and A02 results.

The normalized JSON is the canonical claim, including its service lines. The
original external payload and validation/duplicate history remain in claim_intake.
No dispute, legal eligibility, or verified remittance is inferred by registration.
"""
from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import CheckConstraint, Computed, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.core.base import Base


class CanonicalClaim(Base):
    __tablename__ = "canonical_claim"
    __table_args__ = (
        UniqueConstraint("intake_id", name="uq_canonical_claim_intake"),
        UniqueConstraint("provider_organization_id", "source_system", "source_claim_id", "registration_version", name="uq_canonical_claim_registration_version"),
        UniqueConstraint("provider_organization_id", "source_system", "source_claim_id", "resource_version", name="uq_canonical_claim_resource_version", postgresql_nulls_not_distinct=True),
        UniqueConstraint("supersedes_canonical_claim_id", name="uq_canonical_claim_single_successor"),
        CheckConstraint("(registration_version=1 AND supersedes_canonical_claim_id IS NULL) OR (registration_version>1 AND supersedes_canonical_claim_id IS NOT NULL)", name="chk_canonical_claim_revision_shape"),
        CheckConstraint("resource_version IS NULL OR resource_version ~ '^[A-Za-z0-9.-]{1,64}$'", name="chk_canonical_claim_resource_version"),
        Index("idx_canonical_claim_provider", "provider_organization_id"),
        ForeignKeyConstraint(["intake_id", "provider_organization_id"],
                             ["public.claim_intake.intake_id", "public.claim_intake.provider_organization_id"],
                             name="fk_canonical_claim_intake_owner", ondelete="RESTRICT"),
        CheckConstraint("source_payload_sha256 ~ '^[a-f0-9]{64}$'", name="chk_canonical_claim_source_hash"),
        CheckConstraint("jsonb_typeof(normalized_claim) = 'object' AND COALESCE(jsonb_typeof(normalized_claim->'lines') = 'array', false) AND COALESCE(jsonb_array_length(normalized_claim->'lines'), 0) > 0", name="chk_canonical_claim_normalized_lines"),
        {"schema": "public"},
    )
    canonical_claim_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    intake_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_organization_id: Mapped[PyUUID] = mapped_column(ForeignKey("public.organization.organization_id", ondelete="RESTRICT"), nullable=False)
    registered_by_user_id: Mapped[PyUUID] = mapped_column(ForeignKey("public.app_user.user_id", ondelete="RESTRICT"), nullable=False)
    source_system: Mapped[str] = mapped_column(String(100), nullable=False)
    source_claim_id: Mapped[str] = mapped_column(String(255), nullable=False)
    source_payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    registration_comment: Mapped[str | None] = mapped_column(Text)
    normalized_claim: Mapped[dict] = mapped_column(JSONB, nullable=False)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    registration_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    supersedes_canonical_claim_id: Mapped[PyUUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("public.canonical_claim.canonical_claim_id", name="fk_canonical_claim_previous_revision", ondelete="RESTRICT"))
    resource_version: Mapped[str | None] = mapped_column(Text, Computed("normalized_claim #>> '{provenance,resource_version}'", persisted=True))


class CanonicalClaimAnalysis(Base):
    __tablename__ = "canonical_claim_analysis"
    __table_args__ = (
        UniqueConstraint("canonical_claim_id", "analysis_version", name="uq_canonical_claim_analysis_version"),
        Index("idx_canonical_claim_analysis_claim", "canonical_claim_id"),
        CheckConstraint("analysis_version >= 1", name="chk_canonical_claim_analysis_version"),
        CheckConstraint("source_snapshot_hash ~ '^[a-f0-9]{64}$' AND COALESCE(result->>'source_snapshot_hash' = source_snapshot_hash, false)", name="chk_canonical_claim_analysis_hash"),
        CheckConstraint(
            "review_status IS NULL OR (review_status = 'PENDING_REVIEW' AND "
            "COALESCE(result->>'analysis_status' = 'COMPLETED', false))",
            name="chk_canonical_claim_analysis_review_status",
        ),
        {"schema": "public"},
    )
    analysis_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    canonical_claim_id: Mapped[PyUUID] = mapped_column(ForeignKey("public.canonical_claim.canonical_claim_id", ondelete="RESTRICT"), nullable=False)
    analysis_version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[dict] = mapped_column(JSONB, nullable=False)
    review_status: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
