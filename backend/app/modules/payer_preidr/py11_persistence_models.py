"""Eight PY-11-owned tables. Canonical parents are read-only dependencies."""
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase

from .py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine

SCHEMA = 'pre_idr_payer'


class PY11Base(DeclarativeBase):
    pass


def column(type_, **kw):
    return sa.Column(type_, nullable=False, **kw)


def member_fks():
    return (
        sa.ForeignKeyConstraint(['claim_id', 'dispute_id'], [CanonicalClaim.dispute_claim_id, CanonicalClaim.dispute_id]),
        sa.ForeignKeyConstraint(['line_id', 'dispute_id'], [CanonicalLine.line_item_id, CanonicalLine.dispute_id]),
    )


class PY11AccessGrant(PY11Base):
    __tablename__ = 'py11_access_grants'
    __table_args__ = (*member_fks(), {'schema': SCHEMA})
    subject_reference = column(sa.String(180), primary_key=True)
    dispute_id = sa.Column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), primary_key=True)
    member_key = column(sa.String(64), primary_key=True)
    permission = column(sa.String(60), primary_key=True)
    claim_id = column(sa.Uuid)
    line_id = column(sa.Uuid)
    cycle_id = sa.Column(sa.String(256))
    role = column(sa.String(40))
    policy_reference = column(sa.String(180))
    valid_until = column(sa.DateTime(timezone=True))
    active = column(sa.Boolean)


class PY11Assessment(PY11Base):
    __tablename__ = 'py11_assessments'
    __table_args__ = (sa.UniqueConstraint('id', 'dispute_id', 'scope_key', name='uq_py11_assessment_scope'),
        sa.CheckConstraint('revision > 0', name='ck_py11_assessment_revision'),
        sa.Index('ix_py11_assessment_scope', 'dispute_id', 'scope_key', 'created_at'), {'schema': SCHEMA})
    id = column(sa.Uuid, primary_key=True)
    dispute_id = sa.Column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False)
    scope_key = column(sa.String(64))
    revision = column(sa.Integer)
    actor_reference = column(sa.String(180))
    created_at = column(sa.DateTime(timezone=True))
    assessment_digest = column(sa.String(64))
    response_snapshot = column(sa.Text)
    governance_snapshot = column(sa.Text)
    runtime_digest = column(sa.String(64))
    evidence_snapshot = column(sa.Text)


class PY11ScopeMember(PY11Base):
    __tablename__ = 'py11_scope_members'
    __table_args__ = (*member_fks(),
        sa.ForeignKeyConstraint(['assessment_id', 'dispute_id', 'scope_key'],
            [f'{SCHEMA}.py11_assessments.id', f'{SCHEMA}.py11_assessments.dispute_id', f'{SCHEMA}.py11_assessments.scope_key']),
        {'schema': SCHEMA})
    assessment_id = column(sa.Uuid, primary_key=True)
    line_id = column(sa.Uuid, primary_key=True)
    dispute_id = column(sa.Uuid)
    scope_key = column(sa.String(64))
    claim_id = column(sa.Uuid)
    cycle_id = sa.Column(sa.String(256))


class PY11AssessmentHead(PY11Base):
    __tablename__ = 'py11_assessment_heads'
    __table_args__ = (sa.ForeignKeyConstraint(['assessment_id', 'dispute_id', 'scope_key'],
        [f'{SCHEMA}.py11_assessments.id', f'{SCHEMA}.py11_assessments.dispute_id', f'{SCHEMA}.py11_assessments.scope_key']),
        sa.CheckConstraint('revision > 0', name='ck_py11_head_revision'), {'schema': SCHEMA})
    dispute_id = column(sa.Uuid, primary_key=True)
    scope_key = column(sa.String(64), primary_key=True)
    assessment_id = column(sa.Uuid)
    assessment_digest = column(sa.String(64))
    revision = column(sa.Integer)


class PY11Review(PY11Base):
    __tablename__ = 'py11_reviews'
    __table_args__ = (sa.UniqueConstraint('assessment_id', name='uq_py11_review_assessment'),
        sa.ForeignKeyConstraint(['assessment_id', 'dispute_id', 'scope_key'],
            [f'{SCHEMA}.py11_assessments.id', f'{SCHEMA}.py11_assessments.dispute_id', f'{SCHEMA}.py11_assessments.scope_key']),
        sa.CheckConstraint('revision >= 0', name='ck_py11_review_revision'), {'schema': SCHEMA})
    id = column(sa.Uuid, primary_key=True)
    assessment_id = column(sa.Uuid)
    dispute_id = column(sa.Uuid)
    scope_key = column(sa.String(64))
    assessment_digest = column(sa.String(64))
    revision = column(sa.Integer)
    state = column(sa.String(40))
    package_digest = column(sa.String(64))


class PY11ReviewRevision(PY11Base):
    __tablename__ = 'py11_review_revisions'
    __table_args__ = ({'schema': SCHEMA},)
    review_id = sa.Column(sa.Uuid, sa.ForeignKey(f'{SCHEMA}.py11_reviews.id'), primary_key=True)
    revision = column(sa.Integer, primary_key=True)
    package_snapshot = column(sa.Text)
    package_digest = column(sa.String(64))


class PY11AuditEvent(PY11Base):
    __tablename__ = 'py11_audit_events'
    __table_args__ = (sa.UniqueConstraint('review_id', 'revision', name='uq_py11_audit_revision'), {'schema': SCHEMA})
    id = column(sa.Uuid, primary_key=True)
    assessment_id = sa.Column(sa.Uuid, sa.ForeignKey(f'{SCHEMA}.py11_assessments.id'), nullable=False)
    review_id = sa.Column(sa.Uuid, sa.ForeignKey(f'{SCHEMA}.py11_reviews.id'))
    revision = sa.Column(sa.Integer)
    actor_reference = column(sa.String(180))
    operation = column(sa.String(60))
    occurred_at = column(sa.DateTime(timezone=True))
    payload_snapshot = column(sa.Text)
    payload_digest = column(sa.String(64))


class PY11Idempotency(PY11Base):
    __tablename__ = 'py11_idempotency'
    __table_args__ = ({'schema': SCHEMA},)
    actor_reference = column(sa.String(180), primary_key=True)
    operation = column(sa.String(60), primary_key=True)
    request_key = column(sa.String(128), primary_key=True)
    dispute_id = sa.Column(sa.Uuid, sa.ForeignKey(CanonicalDispute.dispute_id), nullable=False)
    request_digest = column(sa.String(64))
    response_snapshot = column(sa.Text)
