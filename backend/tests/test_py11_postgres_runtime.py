"""Prepared live tests: disabled unless separately approved Stage 5C is explicitly supplied."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, date
import os
from threading import Barrier
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text, update, func
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr import py11_api as api
from app.modules.payer_preidr.py11_db import get_py11_db
from app.modules.payer_preidr.py11_security import member_key, ROLE_PERMISSIONS
from app.modules.payer_preidr.py11_persistence_models import (
    PY11Assessment,PY11ScopeMember,PY11AssessmentHead,PY11Review,PY11ReviewRevision,PY11AuditEvent,PY11Idempotency,PY11AccessGrant,
)
from app.modules.payer_preidr.py07_canonical_models import CanonicalOrganization,CanonicalDispute,CanonicalClaim,CanonicalLine
from app.modules.payer_preidr.py11_providers import BatchRuntime
from app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentRequest
from scripts.py11_stage5c_common import root_path, test_db_dependency as isolated_dependency, RUNTIME, GRANT_ADMIN
from scripts.py11_stage5c_verify import verified_engine, preserved
from py07_test_identity import configure_identity, create_access_token
import test_py11_scoped_integration as upstream_fixture
from test_py11_rule_governance import environment

pytestmark = pytest.mark.skipif(os.environ.get('PY11_STAGE5C_EXECUTE') != '1',
    reason='Separate Stage 5C execution approval and verified manifest are required')
MODELS = (PY11Assessment,PY11ScopeMember,PY11AssessmentHead,PY11Review,PY11ReviewRevision,PY11AuditEvent,PY11Idempotency)
ACTOR = 'synthetic-py11-stage5c-actor'


@pytest.fixture
def live(monkeypatch):
    approval = os.environ['PY11_STAGE5C_APPROVAL']
    require_manifest = os.environ['PY11_STAGE5C_MANIFEST']
    assert require_manifest == str(root_path()/'isolation.json')
    # New canonical identities per test; no TRUNCATE/DELETE of immutable history.
    for name in ('D','C','L1','L2'):
        monkeypatch.setattr(upstream_fixture,name,uuid4())
    scenario = upstream_fixture.scenario.__wrapped__()
    now, scope = upstream_fixture.NOW, scenario['context'].scope
    admin, _ = verified_engine(approval,'runtime')
    runtime = None
    try:
        runtime, _ = verified_engine(approval,'runtime',user=RUNTIME)
        grants_engine, _ = verified_engine(approval,'runtime',user=GRANT_ADMIN)
    except Exception:
        if runtime is not None: runtime.dispose()
        admin.dispose()
        raise
    try:
        with runtime.connect() as connection:
            assert connection.execute(text('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')).one() == (False,)*5
        with Session(admin) as session:
            org = uuid4()
            session.add(CanonicalOrganization(organization_id=org,organization_name='Synthetic PY11',organization_type='PAYER',is_active=True))
            session.flush()
            session.add(CanonicalDispute(dispute_id=scope.dispute_id,organization_id=org,organization_type='PAYER',workflow_side='PAYER'))
            session.flush()
            claim = scope.lines[0].claim_id
            session.add(CanonicalClaim(dispute_claim_id=claim,dispute_id=scope.dispute_id,claim_number=upstream_fixture.NUMBER))
            session.flush()
            for number,member in enumerate(scope.lines):
                session.add(CanonicalLine(line_item_id=member.line_id,dispute_claim_id=member.claim_id,dispute_id=scope.dispute_id,
                    line_number=number+1,service_date=date(2026,11,9),service_code='CPT-A',service_code_system='synthetic-code-system'))
            session.commit()
        # Nonempty upstream records make preservation checks meaningful.
        from app.modules.payer_preidr.py07_persistence_models import PY07AccessGrant
        from app.modules.payer_preidr.py08_persistence_models import PY08AccessGrant
        from app.modules.payer_preidr.py08_persistence_service import scope_key as deadline_scope_key
        with Session(admin) as session:
            first=scope.lines[0]
            session.add(PY07AccessGrant(subject_reference=ACTOR,dispute_id=scope.dispute_id,permission='assessment.read',
                role='ASSESSOR',policy_reference='synthetic-coexistence',valid_until=now+timedelta(days=1),active=True))
            session.add(PY08AccessGrant(subject_reference=ACTOR,dispute_id=scope.dispute_id,
                scope_key=deadline_scope_key(first.claim_id,first.line_id,first.negotiation_cycle_id),claim_id=first.claim_id,
                line_id=first.line_id,cycle_id=first.negotiation_cycle_id,permission='deadline.read',role='REVIEWER',
                policy_reference='synthetic-coexistence',valid_until=now+timedelta(days=1),active=True))
            session.commit()
        with Session(grants_engine) as session:
            for member in scope.lines:
                for permission in ROLE_PERMISSIONS['SUPERVISOR']:
                    session.add(PY11AccessGrant(subject_reference=ACTOR,dispute_id=scope.dispute_id,member_key=member_key(member),
                        permission=permission,claim_id=member.claim_id,line_id=member.line_id,cycle_id=member.negotiation_cycle_id,
                        role='SUPERVISOR',policy_reference='synthetic-test-policy',valid_until=now+timedelta(days=1),active=True))
            session.commit()
        _,registry,governance = environment(scenario)
        state = {'visible':True}
        def provider(session,actor,selected,identifier,evaluated,checked):
            request = BatchAssessmentRequest.model_validate(scenario['payload']).model_copy(update={
                'assessment_id':identifier,'assessment_timestamp':evaluated})
            return BatchRuntime(request=request,context=scenario['context'].model_copy(update={'scope':selected,'evaluation_at':evaluated}),
                governance=governance.model_copy(update={'evaluation_at':evaluated}),registry=registry,py07=scenario['py07'],py08=scenario['py08'])
        configure_identity(monkeypatch)
        api.py11_app.dependency_overrides.update({get_py11_db:isolated_dependency(runtime,require_manifest,approval),
            api.get_py11_clock:lambda:lambda:now,api.get_py11_runtime_provider:lambda:provider,
            api.get_py11_evidence_provider:lambda:lambda *args:state['visible']})
        app = FastAPI()
        app.mount('/api/v1/py11',api.py11_app)
        with TestClient(app,raise_server_exceptions=False,headers={'Authorization':'Bearer '+create_access_token(ACTOR)}) as client:
            yield dict(client=client,admin=admin,runtime=runtime,grants=grants_engine,scope=scope,state=state)
    finally:
        api.py11_app.dependency_overrides.clear()
        for engine in (admin,runtime,grants_engine): engine.dispose()


def assess(s,key='first',**changes):
    body = dict(lines=s['scope'].model_dump(mode='json')['lines'],correlation_id='synthetic-live')
    body.update(changes)
    return s['client'].post(f"/api/v1/py11/disputes/{s['scope'].dispute_id}/assessments",json=body,headers={'Idempotency-Key':key})


def count(s):
    with Session(s['admin']) as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in MODELS)


def test_live_assessment_idempotency_cas_and_evidence_revocation(live):
    s=live
    first=assess(s)
    assert first.status_code==201, first.text
    assert assess(s).json()==first.json()
    assert assess(s,correlation_id='other').status_code==409
    assert assess(s,'stale').status_code==409
    assert assess(s,'next',expected_head_revision=1,expected_head_digest=first.json()['digest']).status_code==201
    before=count(s)
    s['state']['visible']=False
    assert s['client'].get('/api/v1/py11/assessments/'+first.json()['assessment_id']).status_code==403
    assert assess(s).status_code==403
    assert count(s)==before


def test_live_review_lifecycle_and_assessment_binding(live):
    s=live
    assessment=assess(s).json()
    result=s['client'].post('/api/v1/py11/assessments/'+assessment['assessment_id']+'/reviews',headers={'Idempotency-Key':'review'})
    assert result.status_code==201,result.text
    review=result.json()
    for index,action in enumerate(('START','OBSERVE','REQUEST_INFORMATION','START','COMPLETE')):
        body=dict(expected_revision=review['revision'],expected_package_digest=review['package_digest'],
            assessment_digest=assessment['digest'],action=action,rationale='Synthetic review',evidence_references=['synthetic-review'])
        response=s['client'].post('/api/v1/py11/reviews/'+review['review_id']+'/transitions',json=body,headers={'Idempotency-Key':str(index)})
        assert response.status_code==200,response.text
        assert s['client'].post('/api/v1/py11/reviews/'+review['review_id']+'/transitions',json=body,headers={'Idempotency-Key':str(index)}).json()==response.json()
        review=response.json()
    assert review['state']=='COMPLETED' and not review['is_submission_authorization']
    assert all(item['assessment_digest']==assessment['digest'] for item in review['history'])
    assert s['client'].get('/api/v1/py11/assessments/'+assessment['assessment_id']).json()['assessment']==assessment['assessment']


@pytest.mark.parametrize('same_key',[True,False])
def test_live_concurrent_assessment_cas(live,same_key):
    barrier=Barrier(2)
    def worker(index):
        barrier.wait(timeout=10)
        return assess(live,'same' if same_key else str(index))
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(worker,range(2)))
    assert sorted(item.status_code for item in results)==([201,201] if same_key else [201,409])
    if same_key: assert results[0].json()==results[1].json()


def test_live_member_scope_and_revoked_grants(live):
    s=live
    assert assess(s).status_code==201
    lines=s['scope'].model_dump(mode='json')['lines']
    lines[0]['claim_id']=str(uuid4())
    assert assess(s,'foreign',lines=lines).status_code==403
    with s['grants'].begin() as connection:
        connection.execute(update(PY11AccessGrant).where(PY11AccessGrant.dispute_id==s['scope'].dispute_id).values(active=False))
    assert assess(s).status_code==403


@pytest.mark.parametrize('statement',[
    'CREATE TABLE public.py11_forbidden_test(id integer)',
    'CREATE TABLE pre_idr_payer.py11_forbidden_test(id integer)',
    'UPDATE public.dispute_line_item SET service_code=service_code',
    'UPDATE pre_idr_payer.py11_access_grants SET active=true',
    'GRANT py11_stage5c_owner TO py11_stage5c_runtime',
    'UPDATE pre_idr_payer.py07_access_grants SET active=true',
    'UPDATE pre_idr_payer.py08_access_grants SET active=true',
    "SET session_replication_role='replica'",
    'ALTER TABLE pre_idr_payer.py11_assessments DISABLE TRIGGER ALL',
    'TRUNCATE pre_idr_payer.py11_access_grants',
])
def test_live_restricted_sql_denials(live,statement):
    with live['runtime'].connect() as connection:
        with pytest.raises(DBAPIError) as error: connection.exec_driver_sql(statement)
        assert error.value.orig.sqlstate=='42501'


@pytest.mark.parametrize('table',['py11_assessments','py11_scope_members','py11_review_revisions','py11_audit_events','py11_idempotency'])
@pytest.mark.parametrize('operation',['UPDATE','DELETE','TRUNCATE'])
def test_live_owner_immutability(live,table,operation):
    s=live
    assessment=assess(s).json()
    assert s['client'].post('/api/v1/py11/assessments/'+assessment['assessment_id']+'/reviews',headers={'Idempotency-Key':'immutable'}).status_code==201
    with s['admin'].connect() as connection:
        connection.exec_driver_sql('SET ROLE py11_stage5c_owner')
        connection.commit()
        assert connection.exec_driver_sql('SELECT current_user').scalar()=='py11_stage5c_owner'
        before=connection.exec_driver_sql(f'SELECT count(*) FROM pre_idr_payer.{table}').scalar()
        connection.rollback()
        statement=f'UPDATE pre_idr_payer.{table} SET '+('revision=revision' if table=='py11_review_revisions' else
            'scope_key=scope_key' if table in {'py11_assessments','py11_scope_members'} else
            'request_digest=request_digest' if table=='py11_idempotency' else 'payload_digest=payload_digest')
        if operation!='UPDATE': statement=f'{operation} '+('FROM ' if operation=='DELETE' else '')+f'pre_idr_payer.{table}'+(' CASCADE' if operation=='TRUNCATE' else '')
        with pytest.raises(DBAPIError,match='immutable'): connection.exec_driver_sql(statement)
        connection.rollback()
        assert connection.exec_driver_sql(f'SELECT count(*) FROM pre_idr_payer.{table}').scalar()==before


def test_live_audit_failure_rolls_back_all_records(live):
    s=live
    before=count(s)
    with s['admin'].begin() as connection:
        connection.exec_driver_sql('REVOKE INSERT ON pre_idr_payer.py11_audit_events FROM py11_stage5c_runtime')
    try:
        assert assess(s).status_code==503
        assert count(s)==before
    finally:
        with s['admin'].begin() as connection:
            connection.exec_driver_sql('GRANT INSERT ON pre_idr_payer.py11_audit_events TO py11_stage5c_runtime')


def test_live_grant_change_waits_for_advisory_lock(live):
    s=live
    with s['runtime'].connect() as holder:
        holder.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),{'key':f"py11/dispute/{s['scope'].dispute_id}"})
        def revoke():
            with s['grants'].connect() as connection:
                connection.exec_driver_sql("SET LOCAL lock_timeout='300ms'")
                with pytest.raises(DBAPIError) as error:
                    connection.execute(update(PY11AccessGrant).where(PY11AccessGrant.dispute_id==s['scope'].dispute_id).values(active=False))
                assert error.value.orig.sqlstate=='55P03'
        with ThreadPoolExecutor(max_workers=1) as pool: pool.submit(revoke).result(timeout=10)
        holder.rollback()


def test_live_canonical_and_upstream_preservation(live):
    with live['admin'].connect() as connection: before=preserved(connection)
    assert assess(live).status_code==201
    with live['admin'].connect() as connection: assert preserved(connection)==before


def test_live_concurrent_review_cas(live):
    s=live
    assessment=assess(s).json()
    response=s['client'].post('/api/v1/py11/assessments/'+assessment['assessment_id']+'/reviews',headers={'Idempotency-Key':'review'})
    assert response.status_code==201,response.text
    review=response.json()
    barrier=Barrier(2)
    def worker(index):
        barrier.wait(timeout=10)
        return s['client'].post('/api/v1/py11/reviews/'+review['review_id']+'/transitions',
            json=dict(expected_revision=0,expected_package_digest=review['package_digest'],assessment_digest=assessment['digest'],
                action='START',rationale='Synthetic concurrent review',evidence_references=['synthetic-review']),
            headers={'Idempotency-Key':'concurrent-review-'+str(index)}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(worker,range(2)))
    assert sorted(results)==[200,409]


def test_live_unknown_policy_does_not_gain_approval_from_human_review(live):
    api.py11_app.dependency_overrides[api.get_py11_runtime_provider]=lambda:None
    response=assess(live)
    assert response.status_code==201,response.text
    assert response.json()['assessment']['overall_status']=='UNKNOWN'
    assert not response.json()['assessment']['proposed_groups']
