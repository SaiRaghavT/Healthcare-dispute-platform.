"""PY-15-owned operational tables; canonical parents are read-only mappings."""
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from datetime import datetime
from uuid import UUID

from .py07_canonical_models import CanonicalDispute,CanonicalOrganization,CanonicalClaim,CanonicalLine

SCHEMA='pre_idr_payer'


class PY15Base(DeclarativeBase):
    pass


class PY15AccessGrant(PY15Base):
    __tablename__='py15_access_grants'
    __table_args__=(
        sa.ForeignKeyConstraint(['dispute_id'],[CanonicalDispute.dispute_id]),
        sa.ForeignKeyConstraint(['payer_organization_id'],[CanonicalOrganization.organization_id]),
        sa.ForeignKeyConstraint(['claim_id','dispute_id'],[CanonicalClaim.dispute_claim_id,CanonicalClaim.dispute_id]),
        sa.ForeignKeyConstraint(['line_id','dispute_id'],[CanonicalLine.line_item_id,CanonicalLine.dispute_id]),
        {'schema':SCHEMA},
    )
    subject_reference:Mapped[str]=mapped_column(sa.String(180),primary_key=True)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    member_key:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    permission:Mapped[str]=mapped_column(sa.String(60),primary_key=True)
    payer_organization_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    claim_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    line_id:Mapped[UUID|None]=mapped_column(sa.Uuid,nullable=True)
    cycle_id:Mapped[str|None]=mapped_column(sa.String(256),nullable=True)
    role:Mapped[str]=mapped_column(sa.String(40),nullable=False)
    policy_reference:Mapped[str]=mapped_column(sa.String(180),nullable=False)
    valid_until:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    active:Mapped[bool]=mapped_column(sa.Boolean,nullable=False,default=False)


class PY15PolicyBundle(PY15Base):
    __tablename__='py15_policy_bundles'
    __table_args__=(sa.UniqueConstraint('bundle_id','version','state'),{'schema':SCHEMA})
    digest:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    bundle_id:Mapped[str]=mapped_column(sa.String(256),nullable=False)
    version:Mapped[str]=mapped_column(sa.String(128),nullable=False)
    state:Mapped[str]=mapped_column(sa.String(32),nullable=False)
    snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)


class PY15ReleaseRecord(PY15Base):
    __tablename__='py15_release_records'
    __table_args__=({'schema':SCHEMA},)
    digest:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    bundle_digest:Mapped[str]=mapped_column(sa.String(64),sa.ForeignKey(PY15PolicyBundle.digest),nullable=False)
    snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)


class PY15Assessment(PY15Base):
    __tablename__='py15_assessments'
    __table_args__=(
        sa.UniqueConstraint('id','dispute_id','scope_key'),
        sa.UniqueConstraint('dispute_id','scope_key','revision'),sa.CheckConstraint('revision > 0'),
        {'schema':SCHEMA},
    )
    id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,sa.ForeignKey(CanonicalDispute.dispute_id),nullable=False)
    payer_organization_id:Mapped[UUID]=mapped_column(sa.Uuid,sa.ForeignKey(CanonicalOrganization.organization_id),nullable=False)
    scope_key:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    revision:Mapped[int]=mapped_column(sa.Integer,nullable=False)
    actor_reference:Mapped[str]=mapped_column(sa.String(180),nullable=False)
    created_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    scope_snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)
    audit_snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)
    digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)


class PY15ScopeMember(PY15Base):
    __tablename__='py15_scope_members'
    __table_args__=(
        sa.ForeignKeyConstraint(['assessment_id','dispute_id','scope_key'],
            [PY15Assessment.id,PY15Assessment.dispute_id,PY15Assessment.scope_key]),
        sa.ForeignKeyConstraint(['claim_id','dispute_id'],[CanonicalClaim.dispute_claim_id,CanonicalClaim.dispute_id]),
        sa.ForeignKeyConstraint(['line_id','dispute_id'],[CanonicalLine.line_item_id,CanonicalLine.dispute_id]),
        {'schema':SCHEMA},
    )
    assessment_id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    member_key:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    scope_key:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    claim_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    line_id:Mapped[UUID|None]=mapped_column(sa.Uuid,nullable=True)
    cycle_id:Mapped[str|None]=mapped_column(sa.String(256),nullable=True)


class PY15AssessmentHead(PY15Base):
    __tablename__='py15_assessment_heads'
    __table_args__=(sa.ForeignKeyConstraint(['assessment_id','dispute_id','scope_key'],
        [PY15Assessment.id,PY15Assessment.dispute_id,PY15Assessment.scope_key]),{'schema':SCHEMA})
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    scope_key:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    assessment_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    revision:Mapped[int]=mapped_column(sa.Integer,nullable=False)
    digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)


class PY15EvaluationSnapshotRecord(PY15Base):
    __tablename__='py15_evaluation_snapshots'
    __table_args__=(sa.ForeignKeyConstraint(['assessment_id','dispute_id','scope_key'],
        [PY15Assessment.id,PY15Assessment.dispute_id,PY15Assessment.scope_key]),{'schema':SCHEMA})
    digest:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    assessment_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    scope_key:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    evaluation_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    audit_snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)


class PY15NegotiationSession(PY15Base):
    __tablename__='py15_negotiation_sessions'
    __table_args__=(sa.UniqueConstraint('id','dispute_id'),
        sa.ForeignKeyConstraint(['assessment_id','dispute_id','scope_key'],
            [PY15Assessment.id,PY15Assessment.dispute_id,PY15Assessment.scope_key]),
        sa.CheckConstraint('revision > 0'),{'schema':SCHEMA})
    id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    scope_key:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    assessment_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    actor_reference:Mapped[str]=mapped_column(sa.String(180),nullable=False)
    created_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    revision:Mapped[int]=mapped_column(sa.Integer,nullable=False)
    digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)


class PY15NegotiationEvent(PY15Base):
    __tablename__='py15_negotiation_events'
    __table_args__=(sa.UniqueConstraint('session_id','revision'),
        sa.ForeignKeyConstraint(['session_id','dispute_id'],[PY15NegotiationSession.id,PY15NegotiationSession.dispute_id]),
        sa.CheckConstraint('revision > 0'),{'schema':SCHEMA})
    id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    session_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    revision:Mapped[int]=mapped_column(sa.Integer,nullable=False)
    event_type:Mapped[str]=mapped_column(sa.String(40),nullable=False)
    actor_reference:Mapped[str]=mapped_column(sa.String(180),nullable=False)
    created_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    previous_digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)
    digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)


class PY15Idempotency(PY15Base):
    __tablename__='py15_idempotency'
    __table_args__=({'schema':SCHEMA},)
    subject:Mapped[str]=mapped_column(sa.String(180),primary_key=True)
    scope_key:Mapped[str]=mapped_column(sa.String(64),primary_key=True)
    key:Mapped[str]=mapped_column(sa.String(128),primary_key=True)
    operation:Mapped[str]=mapped_column(sa.String(60),nullable=False)
    request_digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    response_snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)
    response_digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)


class PY15AuditEvent(PY15Base):
    __tablename__='py15_audit_events'
    __table_args__=({'schema':SCHEMA},)
    id:Mapped[UUID]=mapped_column(sa.Uuid,primary_key=True)
    dispute_id:Mapped[UUID]=mapped_column(sa.Uuid,sa.ForeignKey(CanonicalDispute.dispute_id),nullable=False)
    scope_key:Mapped[str]=mapped_column(sa.String(64),nullable=False)
    subject:Mapped[str]=mapped_column(sa.String(180),nullable=False)
    operation:Mapped[str]=mapped_column(sa.String(60),nullable=False)
    resource_id:Mapped[UUID]=mapped_column(sa.Uuid,nullable=False)
    created_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    snapshot:Mapped[str]=mapped_column(sa.Text,nullable=False)
    digest:Mapped[str]=mapped_column(sa.String(64),nullable=False)


IMMUTABLE_TABLES = frozenset(t.name for t in PY15Base.metadata.tables.values()) - {
    'py15_access_grants','py15_assessment_heads','py15_negotiation_sessions'}
