"""Audited grant lifecycle on migrated isolated SQLite; no role provisioning."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest.mock import Mock

import pytest
from sqlalchemy import select, func, update, event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.py07_api import py07_app, get_py07_grant_recipient_verifier
from app.modules.payer_preidr import py07_db
from app.modules.payer_preidr.py07_persistence_models import PY07AccessGrant, PY07GrantAuditEvent, PY07Idempotency
from app.modules.payer_preidr.py07_grant_schemas import VerifiedGrantRecipient
from app.modules.payer_preidr.config import settings
from test_py07_secure_api import api_db, CASE, OTHER_CASE, ACTOR, PREFIX, headers

ADMIN="synthetic-admin"
TARGET="synthetic-recipient"


@pytest.fixture
def admin_db(api_db):
    client,engine=api_db
    with Session(engine) as s:
        for permission in ("grant.provision","grant.revoke","grant.list"):
            s.add(PY07AccessGrant(subject_reference=ADMIN,dispute_id=CASE,permission=permission,
                role="GRANT_ADMIN",policy_reference="synthetic-owner-bootstrap",
                valid_until=datetime.now(timezone.utc)+timedelta(days=1),active=True))
        s.commit()
    def sessions():
        with Session(engine,autoflush=False) as s:
            yield s
    def verifier(subject):
        now=datetime.now(timezone.utc)
        return VerifiedGrantRecipient(subject_reference=subject,issuer=settings.py07_jwt_issuer,
            active=subject==TARGET,verified_at=now-timedelta(seconds=1),valid_until=now+timedelta(minutes=5))
    py07_app.dependency_overrides[py07_db.get_py07_admin_db]=sessions
    py07_app.dependency_overrides[get_py07_grant_recipient_verifier]=lambda:verifier
    return client,engine


def body(**changes):
    return dict(subject_reference=TARGET,permission="assessment.read",role="ASSESSOR",
        policy_reference="synthetic-policy",rationale="Synthetic approved access",
        valid_until=(datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat(),**changes)


def provision(client,payload=None,key="grant-1",actor=ADMIN,case=CASE):
    return client.post(f"{PREFIX}/disputes/{case}/grants",json=payload or body(),headers=headers(key,actor))


def revoke(client,grant,key="revoke-1"):
    return client.post(f"{PREFIX}/disputes/{CASE}/grants/revoke",headers=headers(key,ADMIN),json={
        "subject_reference":TARGET,"permission":"assessment.read","policy_reference":"synthetic-revocation",
        "rationale":"Synthetic access removed","expected_digest":grant["digest"]})


def audit_count(engine):
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(PY07GrantAuditEvent))


def test_provision_list_revoke_and_actor_audit(admin_db):
    client,engine=admin_db
    first=provision(client)
    assert first.status_code==200,first.text
    grant=first.json();assert grant["active"] and grant["revision"]==1
    listed=client.get(f"{PREFIX}/disputes/{CASE}/grants",headers=headers(actor=ADMIN))
    assert listed.status_code==200 and grant in listed.json()
    revoked=revoke(client,grant)
    assert revoked.status_code==200 and not revoked.json()["active"] and revoked.json()["revision"]==2
    with Session(engine) as s:
        events=s.scalars(select(PY07GrantAuditEvent).order_by(PY07GrantAuditEvent.revision)).all()
        assert len(events)==2 and all(e.actor_reference==ADMIN and e.dispute_id==CASE for e in events)


@pytest.mark.parametrize("actor,case",[(ACTOR,CASE),(ADMIN,OTHER_CASE),(TARGET,CASE)])
def test_missing_or_wrong_scope_admin_permission_denies(admin_db,actor,case):
    client,engine=admin_db
    assert provision(client,actor=actor,case=case).status_code==403
    assert audit_count(engine)==0


def test_body_actor_and_admin_delegation_rejected(admin_db):
    client,engine=admin_db
    payload=body();payload["actor_reference"]=ADMIN
    assert provision(client,payload).status_code==422
    payload=body();payload.update(role="GRANT_ADMIN",permission="grant.provision")
    assert provision(client,payload).status_code==422
    payload=body();payload["subject_reference"]=ADMIN
    assert provision(client,payload).status_code==403
    assert audit_count(engine)==0


def test_retries_are_idempotent_but_changed_bodies_conflict(admin_db):
    client,engine=admin_db;payload=body()
    first=provision(client,payload)
    assert first.status_code==200
    assert provision(client,payload).json()==first.json()
    payload["rationale"]="different request"
    assert provision(client,payload).status_code==409
    assert audit_count(engine)==1


def test_revocation_retry_and_stale_digest(admin_db):
    client,engine=admin_db
    first=provision(client).json()
    revoked=revoke(client,first)
    assert revoked.status_code==200
    assert revoke(client,first).json()==revoked.json()
    assert revoke(client,first,key="stale").status_code==409
    assert audit_count(engine)==2


def test_missing_recipient_verifier_fails_closed(admin_db):
    client,engine=admin_db
    py07_app.dependency_overrides.pop(get_py07_grant_recipient_verifier)
    response=provision(client)
    assert response.status_code==503 and audit_count(engine)==0


def test_verifier_errors_are_sanitized(admin_db):
    client,engine=admin_db
    py07_app.dependency_overrides[get_py07_grant_recipient_verifier]=lambda:Mock(side_effect=RuntimeError("private directory data"))
    response=provision(client)
    assert response.status_code==503 and "private directory" not in response.text
    assert audit_count(engine)==0


@pytest.mark.parametrize("changes",[{"subject_reference":"inactive-subject"},{"permission":"review.complete"},
    {"valid_until":"2020-01-01T00:00:00Z"},{"valid_until":"2099-01-01T00:00:00Z"}])
def test_invalid_or_unverified_grants_cannot_be_created(admin_db,changes):
    client,engine=admin_db;payload=body();payload.update(changes)
    assert provision(client,payload).status_code in {422,503}
    assert audit_count(engine)==0


def test_revoked_administrator_cannot_retry_or_list(admin_db):
    client,engine=admin_db;payload=body()
    assert provision(client,payload).status_code==200
    with Session(engine) as s:
        s.execute(update(PY07AccessGrant).where(PY07AccessGrant.subject_reference==ADMIN).values(active=False));s.commit()
    assert provision(client,payload).status_code==403
    assert client.get(f"{PREFIX}/disputes/{CASE}/grants",headers=headers(actor=ADMIN)).status_code==403


def test_audit_failure_rolls_back_grant_and_idempotency(admin_db):
    client,engine=admin_db
    def fail(mapper,connection,target):
        raise RuntimeError("synthetic audit failure")
    event.listen(PY07GrantAuditEvent,"before_insert",fail)
    try:
        assert provision(client).status_code==500
    finally:
        event.remove(PY07GrantAuditEvent,"before_insert",fail)
    with Session(engine) as s:
        assert s.get(PY07AccessGrant,(TARGET,CASE,"assessment.read")) is None
        assert s.get(PY07Idempotency,(ADMIN,"grant.provision","grant-1")) is None
    assert audit_count(engine)==0


def test_audit_is_immutable_and_digests_match(admin_db):
    client,engine=admin_db;assert provision(client).status_code==200
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import restore_snapshot,snapshot_digest
    with Session(engine) as s:
        row=s.scalar(select(PY07GrantAuditEvent))
        assert snapshot_digest(restore_snapshot(row.payload_snapshot))==row.payload_digest
    with pytest.raises(DBAPIError):
        with engine.begin() as c:
            c.execute(update(PY07GrantAuditEvent).values(actor_reference="forged"))


def test_concurrent_identical_retries_have_one_audit(admin_db):
    client,engine=admin_db;payload=body();barrier=Barrier(2)
    def send(_):
        barrier.wait(timeout=10)
        return provision(client,payload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(send,range(2)))
    assert [r.status_code for r in responses]==[200,200]
    assert responses[0].json()==responses[1].json() and audit_count(engine)==1


def test_competing_revisions_have_one_winner(admin_db):
    client,engine=admin_db
    original=provision(client).json();barrier=Barrier(2)
    def send(index):
        payload=body();payload.update(expected_digest=original["digest"],rationale=f"revision {index}")
        barrier.wait(timeout=10)
        return provision(client,payload,key=f"revision-{index}").status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send,range(2)))==[200,409]
    assert audit_count(engine)==2


def test_admin_connection_has_no_runtime_fallback(monkeypatch):
    monkeypatch.setattr(settings,"py07_grant_admin_database_url",None)
    factory=Mock(side_effect=AssertionError("must not open runtime engine"))
    monkeypatch.setattr(py07_db,"_session_factory",factory)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        py07_db.open_py07_session(admin=True)
    assert error.value.status_code==503;factory.assert_not_called()
