"""PY-12 operational persistence models under pre_idr_payer; read-only canonical parents are never modified."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .py07_canonical_models import CanonicalClaim, CanonicalDispute, CanonicalLine, CanonicalOrganization

SCHEMA = "pre_idr_payer"


class PY12Base(DeclarativeBase):
    pass


def _col(type_, **kwargs):
    return sa.Column(type_, nullable=False, **kwargs)


class PY12AccessGrant(PY12Base):
    __tablename__ = "py12_access_grants"
    __table_args__ = (
        sa.ForeignKeyConstraint(["dispute_id"], [CanonicalDispute.dispute_id]),
        sa.ForeignKeyConstraint(["payer_organization_id"], [CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(
            ["claim_id", "dispute_id"],
            [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id],
        ),
        sa.ForeignKeyConstraint(
            ["line_id", "dispute_id"],
            [CanonicalLine.line_item_id, CanonicalLine.dispute_id],
        ),
        sa.Index("ix_py12_grants_org_dispute", "payer_organization_id", "dispute_id", "active"),
        {"schema": SCHEMA},
    )

    subject_reference: Mapped[str] = mapped_column(sa.String(180), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    payer_organization_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    member_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    permission: Mapped[str] = mapped_column(sa.String(60), primary_key=True)
    claim_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    line_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    cycle_id: Mapped[str | None] = mapped_column(sa.String(256), nullable=True)
    role: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    policy_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)


class PY12RuleBundleRecord(PY12Base):
    __tablename__ = "py12_rule_bundles"
    __table_args__ = (
        sa.UniqueConstraint("bundle_id", "version", "state", "registry_digest", name="uq_py12_bundle_version_state"),
        sa.UniqueConstraint("bundle_digest", name="uq_py12_bundle_digest"),
        sa.Index("ix_py12_rule_bundles_lookup", "bundle_id", "version", "state"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    bundle_id: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(sa.String(8), nullable=False)
    currency: Mapped[str] = mapped_column(sa.String(3), nullable=False)
    registry_version: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    registry_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    owner_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    approver_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    approval_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    review_due_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    bundle_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    source_hashes_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)


class PY12FinancialReleaseRecord(PY12Base):
    __tablename__ = "py12_release_records"
    __table_args__ = (
        sa.UniqueConstraint("bundle_id", "version", "bundle_digest", name="uq_py12_release_bundle_digest"),
        sa.UniqueConstraint("release_digest", name="uq_py12_release_digest"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    bundle_record_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(f"{SCHEMA}.py12_rule_bundles.id"), nullable=False
    )
    bundle_id: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    released_by_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    release_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    released_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    release_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    release_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY12Assessment(PY12Base):
    __tablename__ = "py12_assessments"
    __table_args__ = (
        sa.UniqueConstraint("id", "dispute_id", "scope_key", name="uq_py12_assessment_scope"),
        sa.UniqueConstraint("dispute_id", "scope_key", "revision", name="uq_py12_assessment_scope_revision"),
        sa.CheckConstraint("revision > 0", name="ck_py12_assessment_revision"),
        sa.Index("ix_py12_assessment_scope", "dispute_id", "scope_key", "created_at"),
        sa.Index("ix_py12_assessment_org", "payer_organization_id", "dispute_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False
    )
    payer_organization_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalOrganization.organization_id), nullable=False
    )
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    selection_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    evaluation_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    response_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    summary_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    runtime_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    canonical_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    upstream_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_id: Mapped[str | None] = mapped_column(sa.String(128), nullable=True)
    bundle_version: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    bundle_digest: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    release_record_id: Mapped[UUID | None] = mapped_column(
        sa.Uuid, sa.ForeignKey(f"{SCHEMA}.py12_release_records.id"), nullable=True
    )
    evidence_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY12ScopeMember(PY12Base):
    __tablename__ = "py12_scope_members"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py12_assessments.id", f"{SCHEMA}.py12_assessments.dispute_id", f"{SCHEMA}.py12_assessments.scope_key"],
        ),
        sa.ForeignKeyConstraint(
            ["claim_id", "dispute_id"],
            [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id],
        ),
        sa.ForeignKeyConstraint(
            ["line_id", "dispute_id"],
            [CanonicalLine.line_item_id, CanonicalLine.dispute_id],
        ),
        {"schema": SCHEMA},
    )

    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    member_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    claim_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    line_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    cycle_id: Mapped[str | None] = mapped_column(sa.String(256), nullable=True)


class PY12UpstreamPin(PY12Base):
    __tablename__ = "py12_assessment_pins"
    __table_args__ = (
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py12_assessments.id"]),
        sa.Index("ix_py12_pins_assessment_source", "assessment_id", "source_agent"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    source_agent: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    contract_version: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    upstream_assessment_id: Mapped[str] = mapped_column(sa.String(256), nullable=False)
    claim_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    line_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    cycle_id: Mapped[str | None] = mapped_column(sa.String(256), nullable=True)
    payload_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    ruleset_version: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    pin_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY12EvaluationSnapshotRecord(PY12Base):
    __tablename__ = "py12_evaluation_snapshots"
    __table_args__ = (
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py12_assessments.id"]),
        sa.UniqueConstraint("audit_digest", name="uq_py12_eval_audit_digest"),
        {"schema": SCHEMA},
    )

    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    evaluation_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    selection_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    evaluation_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    audit_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    input_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    registry_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    policy_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    canonical_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    upstream_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    selected_bundle_digest: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    applied_assumptions_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    result_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    audit_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY12AssessmentHead(PY12Base):
    __tablename__ = "py12_assessment_heads"
    __table_args__ = (
        sa.ForeignKeyConstraint(["payer_organization_id"], [CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py12_assessments.id", f"{SCHEMA}.py12_assessments.dispute_id", f"{SCHEMA}.py12_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision > 0", name="ck_py12_head_revision"),
        {"schema": SCHEMA},
    )

    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    scope_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    payer_organization_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)


class PY12Review(PY12Base):
    __tablename__ = "py12_reviews"
    __table_args__ = (
        sa.UniqueConstraint("assessment_id", name="uq_py12_review_assessment"),
        sa.ForeignKeyConstraint(["payer_organization_id"], [CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py12_assessments.id", f"{SCHEMA}.py12_assessments.dispute_id", f"{SCHEMA}.py12_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision >= 0", name="ck_py12_review_revision"),
        sa.CheckConstraint(
            "state IN ('NOT_REQUIRED', 'PENDING', 'IN_REVIEW', 'COMPLETED', 'REJECTED')",
            name="ck_py12_review_state",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    assessment_actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY12ReviewRevision(PY12Base):
    __tablename__ = "py12_review_revisions"
    __table_args__ = (
        sa.ForeignKeyConstraint(["review_id"], [f"{SCHEMA}.py12_reviews.id"]),
        sa.CheckConstraint("revision >= 0", name="ck_py12_review_rev_nonnegative"),
        sa.CheckConstraint(
            "state IN ('NOT_REQUIRED', 'PENDING', 'IN_REVIEW', 'COMPLETED', 'REJECTED')",
            name="ck_py12_review_rev_state",
        ),
        {"schema": SCHEMA},
    )

    review_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    revision: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    package_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY12AuditEvent(PY12Base):
    __tablename__ = "py12_audit_events"
    __table_args__ = (
        sa.ForeignKeyConstraint(["dispute_id"], [CanonicalDispute.dispute_id]),
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py12_assessments.id"]),
        sa.ForeignKeyConstraint(["review_id"], [f"{SCHEMA}.py12_reviews.id"]),
        sa.UniqueConstraint("review_id", "revision", name="uq_py12_audit_review_revision"),
        sa.Index("ix_py12_audit_dispute_time", "dispute_id", "occurred_at"),
        sa.CheckConstraint("assessment_id IS NOT NULL OR (operation LIKE 'grant.%' AND review_id IS NULL AND revision IS NULL)",
                           name="ck_py12_audit_assessment_or_grant"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    review_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    revision: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    operation: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    payload_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    payload_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY12Idempotency(PY12Base):
    __tablename__ = "py12_idempotency"
    __table_args__ = (
        sa.ForeignKeyConstraint(["dispute_id"], [CanonicalDispute.dispute_id]),
        {"schema": SCHEMA},
    )

    actor_reference: Mapped[str] = mapped_column(sa.String(180), primary_key=True)
    operation: Mapped[str] = mapped_column(sa.String(60), primary_key=True)
    request_key: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    request_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    response_snapshot: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
