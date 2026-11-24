"""Dispute-scoped, CAS-protected grant changes and transactional audit history."""
from uuid import uuid4
from fastapi import HTTPException

from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError, IntegrityError

from .config import settings
from .py07_security import api_error, require_permissions, utc, ROLE_PERMISSIONS
from .py07_canonical_models import CanonicalDispute
from .py07_persistence_models import PY07AccessGrant, PY07GrantAuditEvent
from .py07_grant_schemas import GrantView, VerifiedGrantRecipient
from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest, snapshot_json, restore_snapshot


def _revision(session, row):
    return session.scalar(select(func.max(PY07GrantAuditEvent.revision)).where(
        PY07GrantAuditEvent.dispute_id==row.dispute_id,
        PY07GrantAuditEvent.subject_reference==row.subject_reference,
        PY07GrantAuditEvent.permission==row.permission)) or 0


def _view(session,row,revision=None):
    data={name:getattr(row,name) for name in ("dispute_id","subject_reference","permission","role","policy_reference","active")}
    data.update(valid_until=utc(row.valid_until),revision=_revision(session,row) if revision is None else revision)
    return GrantView(**data,digest=snapshot_digest(data))


def list_grants(session,actor,dispute_id,clock,*,offset=0,limit=100):
    require_permissions(session,actor,dispute_id,{"grant.list"},now=clock(),write=True)
    rows=session.scalars(select(PY07AccessGrant).where(PY07AccessGrant.dispute_id==dispute_id)
        .order_by(PY07AccessGrant.subject_reference,PY07AccessGrant.permission).offset(offset).limit(limit)).all()
    return tuple(_view(session,row) for row in rows)


def change_grant(session,actor,dispute_id,body,key,clock,*,revoke=False,recipient_verifier=None):
    operation="grant.revoke" if revoke else "grant.provision"
    if not isinstance(key,str) or not key.strip() or key!=key.strip() or len(key)>128:
        raise api_error(422,"invalid_idempotency_key","A bounded idempotency key is required.")
    def saved():
        return session.scalar(select(PY07GrantAuditEvent).where(PY07GrantAuditEvent.actor_reference==actor,
            PY07GrantAuditEvent.operation==operation,PY07GrantAuditEvent.request_key==key))
    digest=snapshot_digest((str(dispute_id),body))
    def replay(record):
        if record.dispute_id!=dispute_id or record.request_digest!=digest:
            raise api_error(409,"idempotency_conflict","Idempotency key belongs to a different request.")
        if record.response_snapshot is None:
            raise api_error(409,"request_in_progress","Original request has not completed.")
        return GrantView.model_validate(restore_snapshot(record.response_snapshot))
    try:
        grants=require_permissions(session,actor,dispute_id,{operation},now=clock(),write=True)
        if body.subject_reference==actor:
            raise api_error(403,"self_administration_denied","Administrators cannot change their own grants.")
        existing=saved()
        if existing is not None:
            if any(utc(g.valid_until)<=clock() for g in grants):
                raise api_error(403,"permission_denied","Administrative permission expired.")
            return replay(existing)
        if session.scalar(select(CanonicalDispute.dispute_id).where(CanonicalDispute.dispute_id==dispute_id)) is None:
            raise api_error(404,"not_found","Dispute was not found.")
        row=session.get(PY07AccessGrant,(body.subject_reference,dispute_id,body.permission),populate_existing=True)
        if row is not None and row.role=="GRANT_ADMIN":
            raise api_error(403,"admin_delegation_denied","Administrator grants require out-of-band approval.")
        before=_view(session,row) if row is not None else None
        if revoke and row is None:
            raise api_error(404,"not_found","Grant was not found.")
        if body.expected_digest!=(before.digest if before else None):
            raise api_error(409,"stale_grant","Grant revision has changed.")
        now=clock()
        if revoke:
            if row is None:
                raise api_error(404,"not_found","Grant was not found.")
            row.active=False
            row.policy_reference=body.policy_reference
        else:
            if body.permission not in ROLE_PERMISSIONS[body.role]:
                raise api_error(422,"invalid_permission","Permission is incompatible with the requested role.")
            if body.valid_until<=now or any(body.valid_until>utc(g.valid_until) for g in grants):
                raise api_error(422,"invalid_expiry","Grant expiry exceeds its administrative authorization.")
            if recipient_verifier is None:
                raise api_error(503,"identity_verification_unavailable","Trusted recipient verification is unavailable.")
            try:
                verified=recipient_verifier(body.subject_reference)
                if (not isinstance(verified,VerifiedGrantRecipient) or not verified.active
                    or verified.subject_reference!=body.subject_reference or verified.issuer!=settings.py07_jwt_issuer
                    or verified.verified_at.tzinfo is None or verified.valid_until.tzinfo is None
                    or not verified.verified_at<=now<verified.valid_until):
                    raise ValueError()
            except Exception:
                raise api_error(503,"identity_verification_unavailable","Trusted recipient verification is unavailable.") from None
            if row is None:
                row=PY07AccessGrant(subject_reference=body.subject_reference,dispute_id=dispute_id,permission=body.permission)
                session.add(row)
            row.role=body.role;row.policy_reference=body.policy_reference
            row.valid_until=body.valid_until;row.active=True
        session.flush()
        revision=(before.revision if before else 0)+1
        result=_view(session,row,revision)
        payload={"actor_reference":actor,"operation":operation,"occurred_at":now,"revision":revision,
            "before":before.model_dump(mode="python") if before else None,
            "after":{name:getattr(row,name) for name in ("dispute_id","subject_reference","permission","role","policy_reference","valid_until","active")},
            "rationale":body.rationale,"request_key":key}
        session.add(PY07GrantAuditEvent(id=uuid4(),dispute_id=dispute_id,subject_reference=row.subject_reference,
            permission=row.permission,revision=revision,actor_reference=actor,operation=operation,occurred_at=now,
            payload_snapshot=snapshot_json(payload),payload_digest=snapshot_digest(payload),
            request_key=key,request_digest=digest,response_snapshot=snapshot_json(result)))
        session.flush()
        if any(utc(g.valid_until)<=clock() for g in grants):
            raise api_error(403,"permission_denied","Administrative permission expired.")
        session.commit()
        return result
    except IntegrityError:
        session.rollback()
        require_permissions(session,actor,dispute_id,{operation},now=clock())
        existing=saved()
        if existing is not None:
            return replay(existing)
        raise api_error(409,"concurrent_grant_change","Grant changed concurrently; reload before retrying.") from None
    except HTTPException:
        session.rollback();raise
    except SQLAlchemyError:
        session.rollback()
        raise api_error(503,"persistence_unavailable","Grant administration is unavailable.") from None
    except Exception:
        session.rollback()
        raise api_error(500,"operation_failed","Grant administration could not complete.") from None
