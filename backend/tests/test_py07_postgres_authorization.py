"""Opt-in authorization runtime checks on the independently verified clone.

No roles or memberships are created. These are clone-owner runtime checks, not
proof of the proposed restricted-role matrix. All actors/records are synthetic.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

from alembic import command
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, func, inspect, select, text, update, delete
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.main import app
from app.modules.payer_preidr.py07_api import py07_app, get_py07_grant_recipient_verifier
from app.modules.payer_preidr.py07_db import get_py07_db, get_py07_admin_db
from app.modules.payer_preidr.py07_grant_schemas import VerifiedGrantRecipient
from app.modules.payer_preidr.py07_persistence_models import PY07AccessGrant, PY07GrantAuditEvent
from app.modules.payer_preidr.config import settings
from py07_test_identity import configure_identity, create_access_token


@pytest.fixture(scope="module")
def auth_clone():
    path=os.environ.get("PY07_AUTHZ_CLONE_MANIFEST")
    if not path:
        pytest.skip("Explicitly verified migrated authorization clone required; no shared fallback.")
    from scripts.validate_py07_restored_clone import engine, guard, cfg, fingerprint, public_writes, verify_fixture_rows, setup_read
    m=json.loads(Path(path).read_text())
    assert m["stage"]=="PY07_8D1" and m["synthetic_fixtures"]["status"]=="ready"
    database=m["clone"];db=engine(database)
    with db.begin() as c:
        setup_read(c)
        guard(c,database,clone=True)
        assert c.exec_driver_sql("SELECT version_num FROM public.py07_canonical_alembic_version").scalar()=="20261124_01_py07_authz"
        command.check(cfg(c))
        verify_fixture_rows(c,m["synthetic_fixtures"]["rows"])
        original=m["baseline"]["relations"]
        before=fingerprint(c,original,include_data=False)["schema_sha256"]
        names=[r["name"] for r in original];writes=public_writes(c,names)
    ids=m["synthetic_fixtures"]["ids"]
    case,claim,line=(UUID(ids[k]) for k in ("case","claim","line"))
    tag="S8E4-"+uuid4().hex
    administrator=tag+"-admin";target=tag+"-runtime"
    def sessions():
        with Session(db,autoflush=False) as s:
            guard(s.connection(),database,clone=True)
            s.execute(text("SET LOCAL lock_timeout='5s'"))
            s.execute(text("SET LOCAL statement_timeout='15s'"))
            yield s
    with Session(db) as s:
        guard(s.connection(),database,clone=True)
        for permission in ("grant.provision","grant.revoke","grant.list"):
            s.add(PY07AccessGrant(subject_reference=administrator,dispute_id=case,permission=permission,
                role="GRANT_ADMIN",policy_reference="synthetic-stage-8E4-bootstrap",
                valid_until=datetime.now(timezone.utc)+timedelta(days=1),active=True))
        s.commit()
    previous=dict(py07_app.dependency_overrides)
    patch=pytest.MonkeyPatch();configure_identity(patch)
    def verifier(subject):
        now=datetime.now(timezone.utc)
        return VerifiedGrantRecipient(subject_reference=subject,issuer=settings.py07_jwt_issuer,
            active=subject==target,verified_at=now-timedelta(seconds=1),valid_until=now+timedelta(minutes=5))
    py07_app.dependency_overrides[get_py07_db]=sessions
    py07_app.dependency_overrides[get_py07_admin_db]=sessions
    py07_app.dependency_overrides[get_py07_grant_recipient_verifier]=lambda:verifier
    try:
        with TestClient(app,raise_server_exceptions=False) as client:
            yield dict(engine=db,client=client,case=case,claim=claim,line=line,actor=administrator,target=target)
    finally:
        py07_app.dependency_overrides.clear();py07_app.dependency_overrides.update(previous);patch.undo()
        with db.begin() as c:
            setup_read(c)
            guard(c,database,clone=True)
            assert fingerprint(c,original,include_data=False)["schema_sha256"]==before
            assert public_writes(c,names)==writes,"Canonical/public write counters changed"
        db.dispose()


def headers(clone,key=None,actor=None):
    return {"Authorization":"Bearer "+create_access_token(actor or clone["actor"]),"Idempotency-Key":key or uuid4().hex}


def endpoint(clone):
    return f"/api/v1/py07/disputes/{clone['case']}/grants"


def payload(clone,permission="assessment.read"):
    return dict(subject_reference=clone["target"],permission=permission,
        role="REVIEWER" if permission=="review.start" else "ASSESSOR",
        policy_reference="synthetic-stage-8E4-policy",rationale="Synthetic PostgreSQL validation",
        valid_until=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())


def provision(clone,permission="assessment.read"):
    data=payload(clone,permission)
    current=clone["client"].get(endpoint(clone),headers=headers(clone))
    assert current.status_code==200,current.text
    found=next((x for x in current.json() if x["subject_reference"]==clone["target"] and x["permission"]==permission),None)
    if found is not None:data["expected_digest"]=found["digest"]
    result=clone["client"].post(endpoint(clone),json=data,headers=headers(clone))
    assert result.status_code==200,result.text
    return result.json()


def test_pg_authorization_table_constraints_indexes_and_trigger(auth_clone):
    with auth_clone["engine"].begin() as c:
        inspector=inspect(c);table="py07_grant_audit_events";schema="pre_idr_payer"
        assert inspector.get_pk_constraint(table,schema=schema)["constrained_columns"]==["id"]
        assert len(inspector.get_unique_constraints(table,schema=schema))==2
        fks=inspector.get_foreign_keys(table,schema=schema)
        assert len(fks)==1 and fks[0]["referred_table"]=="dispute_case"
        # Reflection omits the default public schema; verify its exact OID.
        assert c.exec_driver_sql("SELECT count(*) FROM pg_constraint WHERE conrelid='pre_idr_payer.py07_grant_audit_events'::regclass AND confrelid='public.dispute_case'::regclass AND contype='f' AND convalidated").scalar()==1
        assert c.exec_driver_sql("SELECT count(*) FROM pg_indexes WHERE schemaname='pre_idr_payer' AND tablename='py07_grant_audit_events'").scalar()==3
        assert c.exec_driver_sql("SELECT count(*) FROM pg_trigger WHERE tgname='py07_grant_audit_events_immutable' AND tgenabled='O'").scalar()==1


def test_pg_admin_provisions_workflow_and_pending_review(auth_clone):
    for permission in ("assessment.execute","assessment.read","review.create","review.read","review.start"):
        provision(auth_clone,permission)
    response=auth_clone["client"].post(f"/api/v1/py07/disputes/{auth_clone['case']}/assessments",
        headers=headers(auth_clone,actor=auth_clone["target"]),json={"dispute_claim_id":str(auth_clone["claim"]),"line_item_id":str(auth_clone["line"])})
    assert response.status_code==201,response.text
    data=response.json();assert data["eligibility"]["assessment_status"]=="UNKNOWN"
    review=auth_clone["client"].post(f"/api/v1/py07/assessments/{data['assessment_id']}/reviews",
        headers=headers(auth_clone,actor=auth_clone["target"]),json={})
    assert review.status_code==201 and review.json()["package"]["state"]=="PENDING"


def test_pg_nonadmin_and_wrong_dispute_denied(auth_clone):
    client=auth_clone["client"]
    assert client.get(endpoint(auth_clone),headers=headers(auth_clone,actor=auth_clone["target"])).status_code==403
    wrong=f"/api/v1/py07/disputes/{uuid4()}/grants"
    assert client.get(wrong,headers=headers(auth_clone)).status_code==403


def test_pg_retry_revocation_and_audit_integrity(auth_clone):
    grant=provision(auth_clone)
    body=dict(subject_reference=auth_clone["target"],permission="assessment.read",expected_digest=grant["digest"],
        policy_reference="synthetic-revocation",rationale="Synthetic PostgreSQL revocation")
    h=headers(auth_clone)
    first=auth_clone["client"].post(endpoint(auth_clone)+"/revoke",headers=h,json=body)
    assert first.status_code==200 and not first.json()["active"]
    assert auth_clone["client"].post(endpoint(auth_clone)+"/revoke",headers=h,json=body).json()==first.json()
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest,restore_snapshot
    with Session(auth_clone["engine"]) as s:
        rows=s.scalars(select(PY07GrantAuditEvent).where(PY07GrantAuditEvent.actor_reference==auth_clone["actor"])).all()
        assert rows and all(snapshot_digest(restore_snapshot(row.payload_snapshot))==row.payload_digest for row in rows)


def test_pg_concurrent_identical_grant_requests_are_idempotent(auth_clone):
    current=provision(auth_clone);body=payload(auth_clone);body["expected_digest"]=current["digest"]
    h=headers(auth_clone);barrier=Barrier(2)
    def send(_):
        barrier.wait(timeout=10)
        return auth_clone["client"].post(endpoint(auth_clone),headers=h,json=body)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(send,range(2)))
    assert [x.status_code for x in results]==[200,200]
    assert results[0].json()==results[1].json()


def test_pg_competing_grant_revisions_have_one_winner(auth_clone):
    grant=provision(auth_clone);barrier=Barrier(2)
    def send(i):
        body=payload(auth_clone);body.update(expected_digest=grant["digest"],rationale=f"Synthetic competing command {i}")
        barrier.wait(timeout=10)
        return auth_clone["client"].post(endpoint(auth_clone),headers=headers(auth_clone),json=body).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:assert sorted(pool.map(send,range(2)))==[200,409]


@pytest.mark.parametrize("operation",["update","delete"])
def test_pg_grant_audit_is_immutable(auth_clone,operation):
    provision(auth_clone)
    with auth_clone["engine"].begin() as c:
        statement=(update(PY07GrantAuditEvent).values(actor_reference="forged") if operation=="update" else delete(PY07GrantAuditEvent)).where(PY07GrantAuditEvent.actor_reference==auth_clone["actor"])
        with pytest.raises(DBAPIError) as exc:c.execute(statement)
        assert exc.value.orig.sqlstate=="P0001"
        c.rollback()


def test_pg_audit_failure_rolls_back_grant_change(auth_clone):
    grant=provision(auth_clone);body=payload(auth_clone);body["expected_digest"]=grant["digest"]
    def fail(*args):raise RuntimeError("Synthetic audit failure")
    event.listen(PY07GrantAuditEvent,"before_insert",fail)
    try:response=auth_clone["client"].post(endpoint(auth_clone),headers=headers(auth_clone),json=body)
    finally:event.remove(PY07GrantAuditEvent,"before_insert",fail)
    assert response.status_code==500
    rows=auth_clone["client"].get(endpoint(auth_clone),headers=headers(auth_clone)).json()
    assert next(x for x in rows if x["subject_reference"]==auth_clone["target"] and x["permission"]=="assessment.read")==grant


def test_pg_invalid_dispute_fk_is_rejected(auth_clone):
    with auth_clone["engine"].begin() as c:
        with pytest.raises(DBAPIError) as exc:
            c.execute(text("""INSERT INTO pre_idr_payer.py07_grant_audit_events
            (id,dispute_id,subject_reference,permission,revision,actor_reference,operation,occurred_at,payload_snapshot,payload_digest,request_key,request_digest,response_snapshot)
            VALUES (:id,:dispute,'synthetic','assessment.read',1,'synthetic','grant.provision',CURRENT_TIMESTAMP,'synthetic','synthetic',:key,'synthetic','synthetic')"""),
            {"id":uuid4(),"dispute":uuid4(),"key":uuid4().hex})
        assert exc.value.orig.sqlstate=="23503"
        c.rollback()


@pytest.mark.parametrize("table,column",[("public.dispute_case","dispute_id"),
    ("public.dispute_claim","dispute_id"),("public.dispute_line_item","dispute_id"),
    ("pre_idr_payer.py07_access_grants","active")])
def test_pg_existing_read_only_identity_denies_updates(auth_clone,table,column):
    # An existing NOLOGIN role is switched only for this transaction. No role or
    # membership is created/changed, and denied statements cannot alter records.
    with auth_clone["engine"].begin() as c:
        c.exec_driver_sql("SET LOCAL ROLE pg_read_all_data")
        assert not c.exec_driver_sql("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").scalar()
        with pytest.raises(DBAPIError) as error:
            c.exec_driver_sql(f"UPDATE {table} SET {column}={column} WHERE false")
        assert error.value.orig.sqlstate=="42501"
        c.rollback()


def test_pg_read_only_identity_can_use_lock_without_update_grants(auth_clone):
    from app.modules.payer_preidr.py07_security import require_permissions
    with auth_clone["engine"].begin() as c, Session(bind=c) as s:
        c.exec_driver_sql("SET LOCAL ROLE pg_read_all_data")
        permissions=require_permissions(s,auth_clone["actor"],auth_clone["case"],{"grant.list"},
            now=datetime.now(timezone.utc),write=True)
        assert permissions and permissions[0].role=="GRANT_ADMIN"
        assert not c.exec_driver_sql("SELECT has_any_column_privilege(current_user,'public.dispute_case','UPDATE')").scalar()
