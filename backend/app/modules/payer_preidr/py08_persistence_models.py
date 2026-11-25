"""PY-08-owned tables; canonical public mappings are read-only dependencies."""
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine

SCHEMA = "pre_idr_payer"


class PY08Base(DeclarativeBase):
    pass


class PY08AccessGrant(PY08Base):
    __tablename__ = "py08_access_grants"
    __table_args__ = (
        ForeignKeyConstraint(["claim_id", "dispute_id"], [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id]),
        ForeignKeyConstraint(["line_id", "dispute_id"], [CanonicalLine.line_item_id, CanonicalLine.dispute_id]),
        {"schema": SCHEMA})
    subject_reference: Mapped[str] = mapped_column(String(180), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalDispute.dispute_id), primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    permission: Mapped[str] = mapped_column(String(60), primary_key=True)
    claim_id: Mapped[UUID] = mapped_column(Uuid)
    line_id: Mapped[UUID | None] = mapped_column(Uuid)
    cycle_id: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(40))
    policy_reference: Mapped[str] = mapped_column(String(180))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=False)


class PY08Assessment(PY08Base):
    __tablename__ = "py08_assessments"
    __table_args__ = (
        ForeignKeyConstraint(["claim_id", "dispute_id"], [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id]),
        ForeignKeyConstraint(["line_id", "dispute_id"], [CanonicalLine.line_item_id, CanonicalLine.dispute_id]),
        UniqueConstraint("id", "dispute_id", "scope_key", name="uq_py08_assessment_scope"),
        Index("ix_py08_assessment_scope", "dispute_id", "scope_key"), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalDispute.dispute_id))
    claim_id: Mapped[UUID] = mapped_column(Uuid)
    line_id: Mapped[UUID | None] = mapped_column(Uuid)
    cycle_id: Mapped[str] = mapped_column(String(128))
    scope_key: Mapped[str] = mapped_column(String(64))
    actor_reference: Mapped[str] = mapped_column(String(180))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    governing_timezone: Mapped[str | None] = mapped_column(String(100))
    assessment_digest: Mapped[str] = mapped_column(String(64))
    response_snapshot: Mapped[str] = mapped_column(Text)
    governance_snapshot: Mapped[str] = mapped_column(Text)


class PY08DeadlineResult(PY08Base):
    __tablename__ = "py08_deadline_results"
    __table_args__ = (Index("ix_py08_result_assessment", "assessment_id"), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY08Assessment.id))
    rule_id: Mapped[str | None] = mapped_column(String(180))
    milestone_id: Mapped[str | None] = mapped_column(String(180))
    due_date: Mapped[date | None] = mapped_column(Date)
    lifecycle_status: Mapped[str] = mapped_column(String(20))
    payload_snapshot: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))


class PY08EventSnapshot(PY08Base):
    __tablename__ = "py08_event_snapshots"
    __table_args__ = {"schema": SCHEMA}
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY08Assessment.id), primary_key=True)
    preparation_snapshot: Mapped[str] = mapped_column(Text)
    lifecycle_snapshot: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))


class PY08AssessmentHead(PY08Base):
    __tablename__ = "py08_assessment_heads"
    __table_args__ = (
        UniqueConstraint("dispute_id", "scope_key", name="uq_py08_head_scope"),
        ForeignKeyConstraint(["assessment_id", "dispute_id", "scope_key"],
                             [PY08Assessment.id, PY08Assessment.dispute_id, PY08Assessment.scope_key]), {"schema": SCHEMA})
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalDispute.dispute_id))
    scope_key: Mapped[str] = mapped_column(String(64))
    assessment_id: Mapped[UUID] = mapped_column(Uuid)
    assessment_digest: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(Integer)


class PY08AuditEvent(PY08Base):
    __tablename__ = "py08_audit_events"
    __table_args__ = {"schema": SCHEMA}
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(PY08Assessment.id))
    actor_reference: Mapped[str] = mapped_column(String(180))
    operation: Mapped[str] = mapped_column(String(60))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload_snapshot: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))


class PY08Idempotency(PY08Base):
    __tablename__ = "py08_idempotency"
    __table_args__ = {"schema": SCHEMA}
    actor_reference: Mapped[str] = mapped_column(String(180), primary_key=True)
    operation: Mapped[str] = mapped_column(String(60), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(CanonicalDispute.dispute_id))
    scope_key: Mapped[str] = mapped_column(String(64))
    request_digest: Mapped[str] = mapped_column(String(64))
    response_snapshot: Mapped[str | None] = mapped_column(Text)
