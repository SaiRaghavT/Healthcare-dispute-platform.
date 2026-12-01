"""Internal grant administration; actor is a trusted authenticated subject, never body metadata.

No new public API is introduced. Bootstrap admin grants must be installed through
an approved administrative procedure. Database triggers audit every raw grant
change independently; this service adds authenticated intent, CAS and retry data.
"""
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, Field, StrictBool, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .py12_api_schemas import PY12APIModel, Identifier, Digest
from .py12_security import authorize, lock_dispute, member_key, scope_members, ROLE_PERMISSIONS
from .py12_persistence_models import PY12AccessGrant, PY12AuditEvent
from .py12_persistence_service import _key, _replay, _record_idempotency, _clean
from .py07_canonical_models import CanonicalClaim, CanonicalLine
from .py07_security import api_error, utc
from .agents.py07_eligibility_pathway.governance_schemas import snapshot_json, snapshot_digest


class FinancialGrantChange(PY12APIModel):
    action: Literal['create','modify','revoke','expire']
    subject_reference: Identifier
    permission: Identifier
    role: Literal['ASSESSOR','REVIEWER','SUPERVISOR','GRANT_ADMIN'] | None = None
    policy_reference: Identifier | None = None
    valid_until: AwareDatetime | None = None
    active: StrictBool = True
    expected_digest: Digest | None = None

    @model_validator(mode='after')
    def complete(self):
        if self.action in {'create','modify'}:
            if not self.role or self.permission not in ROLE_PERMISSIONS[self.role] or not self.policy_reference or self.valid_until is None:
                raise ValueError('explicit valid role, capability, policy and expiry are required')
        if (self.action=='create') != (self.expected_digest is None):
            raise ValueError('existing grant mutations require the current grant digest')
        return self


def grant_snapshot(row):
    return {name:(utc(getattr(row,name)) if name=='valid_until' else getattr(row,name)) for name in (
        'subject_reference','dispute_id','payer_organization_id','member_key','permission','claim_id','line_id',
        'cycle_id','role','policy_reference','valid_until','active')}


def change_access_grant(session, actor, scope, change, key, clock, *, grants=None):
    """One exact member per atomic authorized mutation; never self-provision."""
    _key(key)
    change=FinancialGrantChange.model_validate(change.model_dump(mode='python') if isinstance(change,FinancialGrantChange) else change)
    _clean(session)
    if actor==change.subject_reference:
        raise api_error(403,'grant_self_administration_denied','Grant administrators cannot change their own grants.')
    members=scope_members(scope)
    if len(members)!=1:
        raise api_error(422,'invalid_grant_scope','Grant operations require one explicit canonical member.')
    capability='grant.provision' if change.action in {'create','modify'} else 'grant.revoke'
    operation='grant.'+change.action
    digest=snapshot_digest((scope,change))
    try:
        lock_dispute(session,scope.dispute_id)
        now=clock()
        org=authorize(session,actor,scope,capability,now,provider=grants)
        cid,lid,cycle=members[0]
        claim=session.get(CanonicalClaim,cid,populate_existing=True)
        line=session.execute(select(CanonicalLine.dispute_claim_id,CanonicalLine.dispute_id)
            .where(CanonicalLine.line_item_id==lid)).one_or_none() if lid else None
        if (claim is None or claim.dispute_id!=scope.dispute_id or claim.claim_number!=scope.claims[0].claim_number
                or lid is not None and (line is None or (line.dispute_claim_id,line.dispute_id)!=(cid,scope.dispute_id))):
            raise api_error(422,'canonical_scope_mismatch','Grant target must match canonical ownership.')
        replay=_replay(session,actor,operation,key,digest)
        if replay is not None:
            session.commit()
            return replay
        mkey=member_key(cid,lid,cycle)
        row=session.scalar(select(PY12AccessGrant).where(PY12AccessGrant.subject_reference==change.subject_reference,
            PY12AccessGrant.dispute_id==scope.dispute_id,PY12AccessGrant.member_key==mkey,
            PY12AccessGrant.permission==change.permission).execution_options(populate_existing=True))
        before=grant_snapshot(row) if row else None
        if change.action=='create' and row is not None:
            raise api_error(409,'grant_exists','Grant already exists.')
        if change.action!='create' and (before is None or snapshot_digest(before)!=change.expected_digest):
            raise api_error(409,'stale_grant','Grant state changed.')
        if change.action in {'create','modify'} and change.valid_until<=now:
            raise api_error(422,'invalid_grant_expiry','A future expiry is required.')
        if change.action=='expire' and utc(row.valid_until)>now:
            raise api_error(409,'grant_not_expired','Grant has not expired.')
        checked=clock()
        authorize(session,actor,scope,capability,checked,provider=grants)
        if change.action in {'create','modify'} and change.valid_until<=checked:
            raise api_error(422,'invalid_grant_expiry','Grant expired during authorization.')
        if row is None:
            row=PY12AccessGrant(subject_reference=change.subject_reference,dispute_id=scope.dispute_id,
                payer_organization_id=org,member_key=mkey,permission=change.permission,claim_id=cid,line_id=lid,cycle_id=cycle)
            session.add(row)
        if change.action in {'create','modify'}:
            # SQLite drops offsets; persist UTC so expiry/CAS semantics agree
            # with PostgreSQL and the existing UTC grant-read contract.
            row.role,row.policy_reference,row.valid_until,row.active=change.role,change.policy_reference,utc(change.valid_until),change.active
        else:
            row.active=False
        after=grant_snapshot(row)
        payload=dict(actor_reference=actor,occurred_at=checked,action=change.action,scope=scope,
            target_subject=change.subject_reference,permission=change.permission,before=before,after=after,
            before_digest=snapshot_digest(before),after_digest=snapshot_digest(after))
        identifier=uuid4()
        session.add(PY12AuditEvent(id=identifier,dispute_id=scope.dispute_id,assessment_id=None,review_id=None,revision=None,
            actor_reference=actor,operation=operation,occurred_at=checked,payload_snapshot=snapshot_json(payload),payload_digest=snapshot_digest(payload)))
        response=dict(audit_id=identifier,operation=operation,grant_digest=snapshot_digest(after),grant=after)
        _record_idempotency(session,actor,operation,key,scope.dispute_id,digest,response,checked)
        session.commit()
        return response
    except IntegrityError:
        session.rollback()
        raise api_error(409,'concurrent_grant_change','Concurrent grant request changed this target.') from None
    except Exception:
        session.rollback()
        raise
