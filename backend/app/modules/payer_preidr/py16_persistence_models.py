"""PY-16 operational persistence models under pre_idr_payer; canonical parents remain read-only."""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .py07_canonical_models import (
    CanonicalClaim,
    CanonicalDispute,
    CanonicalDocument,
    CanonicalLine,
    CanonicalOrganization,
)

SCHEMA = "pre_idr_payer"


class PY16Base(DeclarativeBase):
    pass


class PY16AccessGrant(PY16Base):
    __tablename__ = "py16_access_grants"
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
        sa.Index("ix_py16_grants_org_dispute", "payer_organization_id", "dispute_id", "active"),
        {"schema": SCHEMA},
    )

    subject_reference: Mapped[str] = mapped_column(sa.String(180), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    member_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    permission: Mapped[str] = mapped_column(sa.String(60), primary_key=True)
    payer_organization_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    claim_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    line_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    cycle_id: Mapped[str | None] = mapped_column(sa.String(256), nullable=True)
    role: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    policy_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)


class PY16GrantAuditEvent(PY16Base):
    __tablename__ = "py16_grant_audit_events"
    __table_args__ = (
        sa.Index("ix_py16_grant_audit_dispute", "dispute_id", "occurred_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalOrganization.organization_id), nullable=False
    )
    subject_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    operation: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16PolicyBundle(PY16Base):
    __tablename__ = "py16_policy_bundles"
    __table_args__ = (
        sa.UniqueConstraint("bundle_id", "version", "state", name="uq_py16_bundle_version_state"),
        sa.Index("ix_py16_policy_bundles_lookup", "bundle_id", "version", "state"),
        {"schema": SCHEMA},
    )

    digest: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    bundle_id: Mapped[str] = mapped_column(sa.String(256), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    registry_version: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    registry_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    owner_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    approver_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    review_due_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    source_hashes_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY16ReleaseRecord(PY16Base):
    __tablename__ = "py16_release_records"
    __table_args__ = ({"schema": SCHEMA},)

    digest: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    bundle_digest: Mapped[str] = mapped_column(
        sa.String(64), sa.ForeignKey(f"{SCHEMA}.py16_policy_bundles.digest"), nullable=False
    )
    bundle_id: Mapped[str] = mapped_column(sa.String(256), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    released_by_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    release_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    released_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY16AssessmentRecord(PY16Base):
    __tablename__ = "py16_assessments"
    __table_args__ = (
        sa.UniqueConstraint("id", "dispute_id", "scope_key", name="uq_py16_assessment_scope"),
        sa.UniqueConstraint("dispute_id", "scope_key", "revision", name="uq_py16_assessment_scope_revision"),
        sa.CheckConstraint("revision > 0", name="ck_py16_assessment_revision"),
        sa.CheckConstraint("is_submission_authorization IS FALSE", name="ck_py16_assessment_no_auto_submit"),
        sa.Index("ix_py16_assessment_scope", "dispute_id", "scope_key", "created_at"),
        sa.Index("ix_py16_assessment_org", "payer_organization_id", "dispute_id"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalOrganization.organization_id), nullable=False
    )
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    selection_status: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    overall_status: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    handling_tier: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    bundle_digest: Mapped[str | None] = mapped_column(
        sa.String(64), sa.ForeignKey(f"{SCHEMA}.py16_policy_bundles.digest"), nullable=True
    )
    release_digest: Mapped[str | None] = mapped_column(
        sa.String(64), sa.ForeignKey(f"{SCHEMA}.py16_release_records.digest"), nullable=True
    )
    is_submission_authorization: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    scope_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    audit_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16ScopeMember(PY16Base):
    __tablename__ = "py16_scope_members"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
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


class PY16SourcePinRecord(PY16Base):
    __tablename__ = "py16_source_pins"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        {"schema": SCHEMA},
    )

    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    source_name: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    provider_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    upstream_assessment_id: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    payload_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    pin_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY16EvaluationSnapshotRecord(PY16Base):
    __tablename__ = "py16_evaluation_snapshots"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        {"schema": SCHEMA},
    )

    digest: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    evaluation_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    audit_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY16AssessmentHead(PY16Base):
    __tablename__ = "py16_assessment_heads"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision > 0", name="ck_py16_head_revision"),
        {"schema": SCHEMA},
    )

    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    scope_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    reassessment_pending: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)


class PY16EvidenceRecord(PY16Base):
    __tablename__ = "py16_evidence_records"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    document_id: Mapped[UUID | None] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalDocument.document_id), nullable=True
    )
    evidence_type: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    status: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    evidence_reference: Mapped[str | None] = mapped_column(sa.String(256), nullable=True)
    verified_by_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16ReviewPackageRecord(PY16Base):
    __tablename__ = "py16_review_packages"
    __table_args__ = (
        sa.UniqueConstraint("review_id", "dispute_id", name="uq_py16_review_dispute"),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision >= 0", name="ck_py16_review_revision"),
        {"schema": SCHEMA},
    )

    review_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalOrganization.organization_id), nullable=False
    )
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    disposition: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY16ReviewEventRecord(PY16Base):
    __tablename__ = "py16_review_events"
    __table_args__ = (
        sa.UniqueConstraint("review_id", "revision", name="uq_py16_review_event_rev"),
        sa.ForeignKeyConstraint(
            ["review_id", "dispute_id"],
            [f"{SCHEMA}.py16_review_packages.review_id", f"{SCHEMA}.py16_review_packages.dispute_id"],
        ),
        sa.CheckConstraint("revision > 0", name="ck_py16_review_event_rev"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    review_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    action: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    disposition: Mapped[str | None] = mapped_column(sa.String(40), nullable=True)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    previous_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16ReadinessBlockerRecord(PY16Base):
    __tablename__ = "py16_readiness_blockers"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        {"schema": SCHEMA},
    )

    blocker_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    dimension: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    finding_code: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    severity: Mapped[str] = mapped_column(sa.String(20), nullable=False)
    initial_status: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16CorrectiveActionRecord(PY16Base):
    __tablename__ = "py16_corrective_actions"
    __table_args__ = (
        sa.ForeignKeyConstraint(["blocker_id"], [f"{SCHEMA}.py16_readiness_blockers.blocker_id"]),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        {"schema": SCHEMA},
    )

    action_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    blocker_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    target_status: Mapped[str] = mapped_column(sa.String(24), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16ReassessmentEventRecord(PY16Base):
    __tablename__ = "py16_reassessment_events"
    __table_args__ = (
        sa.ForeignKeyConstraint(["prior_assessment_id"], [f"{SCHEMA}.py16_assessments.id"]),
        sa.ForeignKeyConstraint(["new_assessment_id"], [f"{SCHEMA}.py16_assessments.id"]),
        {"schema": SCHEMA},
    )

    reassessment_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    prior_assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    prior_assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    new_assessment_id: Mapped[UUID | None] = mapped_column(sa.Uuid, nullable=True)
    new_assessment_digest: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    requested_by_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16EscalationQueueRecord(PY16Base):
    __tablename__ = "py16_escalation_queues"
    __table_args__ = (
        sa.UniqueConstraint("queue_entry_id", "dispute_id", name="uq_py16_queue_dispute"),
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        sa.CheckConstraint("revision >= 0", name="ck_py16_queue_revision"),
        {"schema": SCHEMA},
    )

    queue_entry_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalOrganization.organization_id), nullable=False
    )
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    queue_type: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    queue_state: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    assigned_to_reference: Mapped[str | None] = mapped_column(sa.String(180), nullable=True)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)


class PY16EscalationQueueEventRecord(PY16Base):
    __tablename__ = "py16_escalation_queue_events"
    __table_args__ = (
        sa.UniqueConstraint("queue_entry_id", "revision", name="uq_py16_queue_event_rev"),
        sa.ForeignKeyConstraint(
            ["queue_entry_id", "dispute_id"],
            [f"{SCHEMA}.py16_escalation_queues.queue_entry_id", f"{SCHEMA}.py16_escalation_queues.dispute_id"],
        ),
        sa.CheckConstraint("revision > 0", name="ck_py16_queue_event_rev"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    queue_entry_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    action: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    actor_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    previous_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16HandoffRecord(PY16Base):
    __tablename__ = "py16_handoff_records"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["assessment_id", "dispute_id", "scope_key"],
            [f"{SCHEMA}.py16_assessments.id", f"{SCHEMA}.py16_assessments.dispute_id", f"{SCHEMA}.py16_assessments.scope_key"],
        ),
        sa.ForeignKeyConstraint(
            ["review_id", "dispute_id"],
            [f"{SCHEMA}.py16_review_packages.review_id", f"{SCHEMA}.py16_review_packages.dispute_id"],
        ),
        sa.CheckConstraint("is_submission_authorization IS FALSE", name="ck_py16_handoff_no_auto_submit"),
        {"schema": SCHEMA},
    )

    handoff_id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    payer_organization_id: Mapped[UUID] = mapped_column(
        sa.Uuid, sa.ForeignKey(CanonicalOrganization.organization_id), nullable=False
    )
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    assessment_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    assessment_revision: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    assessment_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    review_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    review_package_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    bundle_digest: Mapped[str] = mapped_column(
        sa.String(64), sa.ForeignKey(f"{SCHEMA}.py16_policy_bundles.digest"), nullable=False
    )
    release_digest: Mapped[str] = mapped_column(
        sa.String(64), sa.ForeignKey(f"{SCHEMA}.py16_release_records.digest"), nullable=False
    )
    status: Mapped[str] = mapped_column(sa.String(40), nullable=False)
    prepared_by_reference: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    prepared_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    is_submission_authorization: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    handoff_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16Idempotency(PY16Base):
    __tablename__ = "py16_idempotency"
    __table_args__ = ({"schema": SCHEMA},)

    subject: Mapped[str] = mapped_column(sa.String(180), primary_key=True)
    scope_key: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    key: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    operation: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    request_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    response_snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    response_digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


class PY16AuditEvent(PY16Base):
    __tablename__ = "py16_audit_events"
    __table_args__ = (
        sa.Index("ix_py16_audit_dispute_time", "dispute_id", "created_at"),
        {"schema": SCHEMA},
    )

    id: Mapped[UUID] = mapped_column(sa.Uuid, primary_key=True)
    dispute_id: Mapped[UUID] = mapped_column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False)
    scope_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    subject: Mapped[str] = mapped_column(sa.String(180), nullable=False)
    operation: Mapped[str] = mapped_column(sa.String(60), nullable=False)
    resource_id: Mapped[UUID] = mapped_column(sa.Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    snapshot: Mapped[str] = mapped_column(sa.Text, nullable=False)
    digest: Mapped[str] = mapped_column(sa.String(64), nullable=False)


MUTABLE_HEAD_TABLES = frozenset(
    {
        "py16_access_grants",
        "py16_assessment_heads",
        "py16_review_packages",
        "py16_escalation_queues",
    }
)
IMMUTABLE_TABLES = frozenset(t.name for t in PY16Base.metadata.tables.values()) - MUTABLE_HEAD_TABLES
