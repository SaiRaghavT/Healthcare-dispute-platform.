"""Additive PY-07 persistence; legacy dispute metadata remains untouched."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .py07_canonical_models import CanonicalDispute as Dispute, CanonicalClaim, CanonicalLine


SCHEMA = "pre_idr_payer"


class PY07Base(DeclarativeBase):
    pass


class PY07AccessGrant(PY07Base):
    __tablename__ = "py07_access_grants"
    __table_args__ = {"schema": SCHEMA}
    subject_reference: Mapped[str] = mapped_column(String(180), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(Dispute.id), primary_key=True)
    permission: Mapped[str] = mapped_column(String(60), primary_key=True)
    role: Mapped[str] = mapped_column(String(40))
    policy_reference: Mapped[str] = mapped_column(String(180))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=False)


class PY07Assessment(PY07Base):
    __tablename__ = "py07_assessments"
    __table_args__ = (Index("ix_py07_assessments_dispute_id", "dispute_id"),
        ForeignKeyConstraint(["dispute_claim_id", "dispute_id"],
                             [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id]),
        ForeignKeyConstraint(["line_item_id", "dispute_id"],
                             [CanonicalLine.line_item_id, CanonicalLine.dispute_id]), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(Dispute.id))
    dispute_claim_id: Mapped[UUID] = mapped_column(Uuid)
    line_item_id: Mapped[UUID | None] = mapped_column(Uuid)
    scope_key: Mapped[str] = mapped_column(String(100))
    actor_reference: Mapped[str] = mapped_column(String(180))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    assessment_digest: Mapped[str] = mapped_column(String(64))
    preparation_snapshot: Mapped[str] = mapped_column(Text)
    eligibility_snapshot: Mapped[str] = mapped_column(Text)
    governance_snapshot: Mapped[str] = mapped_column(Text)
    review_snapshot: Mapped[str] = mapped_column(Text)
    ruleset_version: Mapped[str] = mapped_column(String(180))


class PY07CandidateResult(PY07Base):
    __tablename__ = "py07_candidate_results"
    __table_args__ = {"schema": SCHEMA}
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY07Assessment.id), primary_key=True)
    payload_snapshot: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))


class PY07AssessmentHead(PY07Base):
    __tablename__ = "py07_assessment_heads"
    __table_args__ = (UniqueConstraint("dispute_id", "scope_key", name="uq_py07_head_scope"), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(Dispute.id))
    scope_key: Mapped[str] = mapped_column(String(100))
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY07Assessment.id))
    assessment_digest: Mapped[str] = mapped_column(String(64))


class PY07Review(PY07Base):
    __tablename__ = "py07_reviews"
    __table_args__ = (Index("ix_py07_reviews_assessment_id", "assessment_id"),
                      Index("ix_py07_reviews_dispute_id", "dispute_id"), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY07Assessment.id))
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(Dispute.id))
    assessment_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer)
    package_digest: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(40))


class PY07ReviewRevision(PY07Base):
    __tablename__ = "py07_review_revisions"
    __table_args__ = {"schema": SCHEMA}
    review_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY07Review.id), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    package_snapshot: Mapped[str] = mapped_column(Text)
    package_digest: Mapped[str] = mapped_column(String(64))
    actor_reference: Mapped[str] = mapped_column(String(180))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PY07AuditEvent(PY07Base):
    __tablename__ = "py07_audit_events"
    __table_args__ = (UniqueConstraint("review_id", "revision", name="uq_py07_audit_review_revision"), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY07Assessment.id))
    review_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(PY07Review.id), nullable=True)
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_reference: Mapped[str] = mapped_column(String(180))
    operation: Mapped[str] = mapped_column(String(60))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload_snapshot: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))


class PY07Idempotency(PY07Base):
    __tablename__ = "py07_idempotency"
    __table_args__ = {"schema": SCHEMA}
    actor_reference: Mapped[str] = mapped_column(String(180), primary_key=True)
    operation: Mapped[str] = mapped_column(String(60), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(Dispute.id))
    request_digest: Mapped[str] = mapped_column(String(64))
    response_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)


class PY07GrantAuditEvent(PY07Base):
    __tablename__ = "py07_grant_audit_events"
    __table_args__ = (UniqueConstraint("dispute_id", "subject_reference", "permission", "revision",
                                     name="uq_py07_grant_revision"),
                      UniqueConstraint("actor_reference","operation","request_key",name="uq_py07_grant_retry"),
                      {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(Dispute.id))
    subject_reference: Mapped[str] = mapped_column(String(180))
    permission: Mapped[str] = mapped_column(String(60))
    revision: Mapped[int] = mapped_column(Integer)
    actor_reference: Mapped[str] = mapped_column(String(180))
    operation: Mapped[str] = mapped_column(String(60))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload_snapshot: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    response_snapshot: Mapped[str] = mapped_column(Text)
