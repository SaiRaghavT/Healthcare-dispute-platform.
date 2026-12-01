"""PY-13 operational persistence models under pre_idr_payer; read-only canonical parents are never modified."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .py07_canonical_models import CanonicalClaim, CanonicalDispute, CanonicalLine, CanonicalOrganization

SCHEMA = "pre_idr_payer"


class PY13Base(DeclarativeBase):
    pass


class PY13AccessGrant(PY13Base):
    __tablename__ = "py13_access_grants"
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
        sa.Index("ix_py13_grants_org_dispute", "payer_organization_id", "dispute_id", "active"),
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


class PY13RuleBundleRecord(PY13Base):
    __tablename__ = "py13_rule_bundles"
    __table_args__ = (
        sa.UniqueConstraint("bundle_id", "version", "state", "registry_digest", name="uq_py13_bundle_version_state"),
        sa.UniqueConstraint("bundle_digest", name="uq_py13_bundle_digest"),
        sa.Index("ix_py13_rule_bundles_lookup", "bundle_id", "version", "state"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    bundle_id: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(sa.String(8), nullable=False)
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


class PY13TriageReleaseRecord(PY13Base):
    __tablename__ = "py13_release_records"
    __table_args__ = (
        sa.UniqueConstraint("bundle_id", "version", "bundle_digest", name="uq_py13_release_bundle_digest"),
        sa.UniqueConstraint("release_digest", name="uq_py13_release_digest"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    bundle_record_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(f"{SCHEMA}.py13_rule_bundles.id"), nullable=False
    )
    bundle_id: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    released_by_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    release_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    released_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    release_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    release_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY13Assessment(PY13Base):
    __tablename__ = "py13_assessments"
    __table_args__ = (
        sa.UniqueConstraint("id", "dispute_id", "scope_key", name="uq_py13_assessment_scope"),
        sa.UniqueConstraint("dispute_id", "scope_key", "revision", name="uq_py13_assessment_scope_revision"),
        sa.CheckConstraint("revision > 0", name="ck_py13_assessment_revision"),
        sa.CheckConstraint(
            "priority IS NULL OR priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')",
            name="ck_py13_assessment_priority",
        ),
        sa.CheckConstraint(
            "handling_tier IS NULL OR handling_tier IN ('TIER_1', 'TIER_2', 'TIER_3')",
            name="ck_py13_assessment_tier",
        ),
        sa.Index("ix_py13_assessment_scope", "dispute_id", "scope_key", "created_at"),
        sa.Index("ix_py13_assessment_org", "payer_organization_id", "dispute_id"),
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
    priority_status: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    priority: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    tier_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    handling_tier: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    escalation_required: Mapped[bool] = mapped_column(sa.Boolean, nullable=False)
    human_review_required: Mapped[bool] = mapped_column(sa.Boolean, nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    response_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    explanation_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    runtime_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    canonical_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    upstream_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_id: Mapped[str | None] = mapped_column(sa.String(128), nullable=True)
    bundle_version: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    bundle_digest: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    release_record_id: Mapped[UUID | None] = mapped_column(
        sa.Uuid, sa.ForeignKey(f"{SCHEMA}.py13_release_records.id"), nullable=True
    )
    evidence_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY13ScopeMember(PY13Base):
    __tablename__ = "py13_scope_members"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py13_assessments.id", f"{SCHEMA}.py13_assessments.dispute_id", f"{SCHEMA}.py13_assessments.scope_key"],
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


class PY13UpstreamPin(PY13Base):
    __tablename__ = "py13_assessment_pins"
    __table_args__ = (
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py13_assessments.id"]),
        sa.Index("ix_py13_pins_assessment_source", "assessment_id", "source_agent"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    source_agent: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    contract_version: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    upstream_assessment_id: Mapped[str] = mapped_column(sa.String(256), nullable=False)
    payload_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    versions_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    valid_until: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    pin_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY13HandlingSignalRecord(PY13Base):
    __tablename__ = "py13_handling_signals"
    __table_args__ = (
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py13_assessments.id"]),
        sa.UniqueConstraint("assessment_id", "factor", name="uq_py13_signal_assessment_factor"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    factor: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    availability: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    value: Mapped[str | None] = mapped_column(sa.String(256), nullable=True)
    source_reference: Mapped[str] = mapped_column(sa.String(256), nullable=False)
    evidence_references_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    observed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    signal_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY13EvaluationSnapshotRecord(PY13Base):
    __tablename__ = "py13_evaluation_snapshots"
    __table_args__ = (
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py13_assessments.id"]),
        sa.UniqueConstraint("audit_digest", name="uq_py13_eval_audit_digest"),
        {"schema": SCHEMA},
    )

    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    evaluation_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    selection_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    tier_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    selected_handling_tier: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    audit_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    input_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    registry_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    policy_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    canonical_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    upstream_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    selected_bundle_digest: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    handling_inputs_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    explanation_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    scoped_result_digest: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    result_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    audit_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY13AssessmentHead(PY13Base):
    __tablename__ = "py13_assessment_heads"
    __table_args__ = (
        sa.ForeignKeyConstraint(["payer_organization_id"], [CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py13_assessments.id", f"{SCHEMA}.py13_assessments.dispute_id", f"{SCHEMA}.py13_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision > 0", name="ck_py13_head_revision"),
        {"schema": SCHEMA},
    )

    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    scope_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    payer_organization_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)


class PY13Review(PY13Base):
    __tablename__ = "py13_reviews"
    __table_args__ = (
        sa.UniqueConstraint("assessment_id", name="uq_py13_review_assessment"),
        sa.ForeignKeyConstraint(["payer_organization_id"], [CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py13_assessments.id", f"{SCHEMA}.py13_assessments.dispute_id", f"{SCHEMA}.py13_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision >= 0", name="ck_py13_review_revision"),
        sa.CheckConstraint(
            "state IN ('NOT_REQUIRED', 'PENDING', 'IN_REVIEW', 'COMPLETED', 'REJECTED')",
            name="ck_py13_review_state",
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


class PY13ReviewRevision(PY13Base):
    __tablename__ = "py13_review_revisions"
    __table_args__ = (
        sa.ForeignKeyConstraint(["review_id"], [f"{SCHEMA}.py13_reviews.id"]),
        sa.CheckConstraint("revision >= 0", name="ck_py13_review_rev_nonnegative"),
        sa.CheckConstraint(
            "state IN ('NOT_REQUIRED', 'PENDING', 'IN_REVIEW', 'COMPLETED', 'REJECTED')",
            name="ck_py13_review_rev_state",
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


class PY13QueueEntry(PY13Base):
    __tablename__ = "py13_queue_entries"
    __table_args__ = (
        sa.UniqueConstraint("assessment_id", name="uq_py13_queue_assessment"),
        sa.ForeignKeyConstraint(["payer_organization_id"], [CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py13_assessments.id", f"{SCHEMA}.py13_assessments.dispute_id", f"{SCHEMA}.py13_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision >= 0", name="ck_py13_queue_revision"),
        sa.CheckConstraint(
            "queue_type IN ('STANDARD', 'ESCALATION', 'HUMAN_REVIEW')",
            name="ck_py13_queue_type",
        ),
        sa.CheckConstraint(
            "queue_state IN ('UNASSIGNED', 'ASSIGNED', 'ESCALATED', 'IN_REVIEW', 'COMPLETED', 'CLOSED')",
            name="ck_py13_queue_state",
        ),
        sa.CheckConstraint(
            "priority IS NULL OR priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')",
            name="ck_py13_queue_priority",
        ),
        sa.CheckConstraint(
            "handling_tier IS NULL OR handling_tier IN ('TIER_1', 'TIER_2', 'TIER_3')",
            name="ck_py13_queue_tier",
        ),
        sa.Index("ix_py13_queue_lookup", "payer_organization_id", "dispute_id", "queue_type", "queue_state"),
        sa.Index("ix_py13_queue_assignee", "assigned_to_reference", "queue_state"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    queue_type: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    queue_state: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    assigned_to_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    priority: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    handling_tier: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    escalation_required: Mapped[bool] = mapped_column(sa.Boolean, nullable=False)
    human_review_required: Mapped[bool] = mapped_column(sa.Boolean, nullable=False)
    package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY13QueueRevision(PY13Base):
    __tablename__ = "py13_queue_revisions"
    __table_args__ = (
        sa.ForeignKeyConstraint(["queue_entry_id"], [f"{SCHEMA}.py13_queue_entries.id"]),
        sa.CheckConstraint("revision >= 0", name="ck_py13_queue_rev_nonnegative"),
        sa.CheckConstraint(
            "queue_state IN ('UNASSIGNED', 'ASSIGNED', 'ESCALATED', 'IN_REVIEW', 'COMPLETED', 'CLOSED')",
            name="ck_py13_queue_rev_state",
        ),
        {"schema": SCHEMA},
    )

    queue_entry_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    revision: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    assigned_to_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    queue_state: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    package_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY13AuditEvent(PY13Base):
    __tablename__ = "py13_audit_events"
    __table_args__ = (
        sa.ForeignKeyConstraint(["dispute_id"], [CanonicalDispute.dispute_id]),
        sa.ForeignKeyConstraint(["assessment_id"], [f"{SCHEMA}.py13_assessments.id"]),
        sa.ForeignKeyConstraint(["review_id"], [f"{SCHEMA}.py13_reviews.id"]),
        sa.ForeignKeyConstraint(["queue_entry_id"], [f"{SCHEMA}.py13_queue_entries.id"]),
        sa.UniqueConstraint("review_id", "revision", name="uq_py13_audit_review_revision"),
        sa.UniqueConstraint("queue_entry_id", "revision", name="uq_py13_audit_queue_revision"),
        sa.Index("ix_py13_audit_dispute_time", "dispute_id", "occurred_at"),
        sa.CheckConstraint(
            "assessment_id IS NOT NULL OR (operation LIKE 'grant.%' AND review_id IS NULL AND queue_entry_id IS NULL AND revision IS NULL)",
            name="ck_py13_audit_assessment_or_grant",
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    review_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    queue_entry_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    revision: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    operation: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    payload_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    payload_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY13Idempotency(PY13Base):
    __tablename__ = "py13_idempotency"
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
