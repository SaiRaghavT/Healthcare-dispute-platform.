"""Opt-in Stage 5C tests against the approved independent PostgreSQL cluster.

PY08_STAGE5C_MANIFEST is supplied only to this test process, never application
configuration. Synthetic fixtures are appended; immutable tables are not reset.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from threading import Barrier, Event
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import URL, create_engine, delete, event, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.main import app
from app.modules.payer_preidr.py07_canonical_models import (
    CanonicalOrganization, CanonicalDispute, CanonicalClaim, CanonicalLine, CanonicalDocument,
)
from app.modules.payer_preidr.py07_persistence_models import PY07AccessGrant
from app.modules.payer_preidr.py08_api import (
    py08_app, get_py08_clock, get_py08_source_provider, get_py08_policy_provider,
)
from app.modules.payer_preidr.py08_db import get_py08_db
from app.modules.payer_preidr.py08_persistence_models import (
    PY08AccessGrant, PY08Assessment, PY08DeadlineResult, PY08EventSnapshot,
    PY08AssessmentHead, PY08AuditEvent, PY08Idempotency,
)
from app.modules.payer_preidr.py08_persistence_service import DeadlineSourceSnapshot, scope_key
from py07_test_identity import configure_identity, create_access_token
from test_py08_protected_api import install_sources_and_policy
from test_py08_rule_governance import NOW

pytestmark = pytest.mark.skipif(not os.environ.get('PY08_STAGE5C_MANIFEST'), reason='Approved isolated Stage 5C target not supplied')
MODELS = (PY08Assessment, PY08DeadlineResult, PY08EventSnapshot, PY08AssessmentHead, PY08AuditEvent, PY08Idempotency)
PREFIX = '/api/v1/py08'
ACTOR = 'synthetic-stage5c-actor'


def headers(key='initial', actor=ACTOR):
    return {'Authorization': f'Bearer {create_access_token(actor)}', 'Idempotency-Key': key}


def counts(engine):
    with Session(engine) as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in MODELS)


@pytest.fixture(scope='module')
def pg_engines():
    root = Path(os.environ['LOCALAPPDATA'])/'PY08'/'Stage5C'
    path = Path(os.environ['PY08_STAGE5C_MANIFEST'])
    assert path.resolve() == (root/'isolation.json').resolve()
    manifest = json.loads(path.read_text())
    assert (manifest['host'], manifest['port'], manifest['database']) == ('127.0.0.1', 5433, 'py08_stage5c_test')
    assert Path(manifest['data_directory']).resolve() == (root/'data').resolve()
    assert manifest['system_identifier'] != '7681624301447879204'
    def make(user, password_file):
        return create_engine(URL.create('postgresql+psycopg', username=user,
            password=(root/password_file).read_text().strip(), host='127.0.0.1', port=5433,
            database='py08_stage5c_test'), hide_parameters=True)
    admin = make('py08_test_bootstrap', 'bootstrap.pw')
    runtime = make('py08_stage5c_runtime', 'runtime.pw')
    with admin.connect() as connection:
        row = connection.execute(text("SELECT current_database(),host(inet_server_addr()),inet_server_port(),"
            "current_setting('data_directory'),system_identifier::text FROM pg_control_system()")).one()
        assert row[:3] == ('py08_stage5c_test', '127.0.0.1', 5433)
        assert Path(row[3]).resolve() == (root/'data').resolve() and row[4] == manifest['system_identifier']
    with runtime.connect() as connection:
        assert connection.execute(text("SELECT current_database(),host(inet_server_addr()),inet_server_port(),current_user,session_user")).one() == (
            'py08_stage5c_test', '127.0.0.1', 5433, 'py08_stage5c_runtime', 'py08_stage5c_runtime')
        assert connection.execute(text("SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user")).one() == (False,)*5
    yield admin, runtime
    runtime.dispose()
    admin.dispose()


@pytest.fixture
def pg_api(pg_engines, monkeypatch):
    admin, runtime = pg_engines
    configure_identity(monkeypatch)
    case, claim, line, org, other_case = (uuid4() for _ in range(5))
    with Session(admin) as session:
        session.add(CanonicalOrganization(organization_id=org, organization_name='Synthetic Stage5C payer', organization_type='PAYER', is_active=True))
        session.flush()
        for identifier in (case, other_case):
            session.add(CanonicalDispute(dispute_id=identifier, organization_id=org, organization_type='PAYER', workflow_side='PAYER', source_system='synthetic-stage5c'))
        session.flush()
        session.add(CanonicalClaim(dispute_claim_id=claim, dispute_id=case, claim_number='synthetic-stage5c', source_system='synthetic'))
        session.flush()
        session.add(CanonicalLine(line_item_id=line, dispute_claim_id=claim, dispute_id=case, line_number=1, service_date=date(2026,7,1), source_system='synthetic'))
        session.flush()
        for permission in ('deadline.assess', 'deadline.read', 'deadline.monitor'):
            session.add(PY08AccessGrant(subject_reference=ACTOR, dispute_id=case, claim_id=claim, line_id=line,
                cycle_id='synthetic-cycle', scope_key=scope_key(claim,line,'synthetic-cycle'), permission=permission,
                role='ASSESSOR', policy_reference='synthetic-stage5c-policy', valid_until=NOW+timedelta(days=365), active=True))
        session.add(PY07AccessGrant(subject_reference=ACTOR, dispute_id=case, permission='assessment.read',
            role='ASSESSOR', policy_reference='synthetic-stage5c-py07', valid_until=NOW+timedelta(days=365), active=True))
        session.commit()
    previous = dict(py08_app.dependency_overrides)
    def sessions():
        with Session(runtime, autoflush=False) as session:
            # Dedicated test injection never changes the production routing guard.
            actual = session.execute(text('SELECT current_database(),host(inet_server_addr()),inet_server_port(),current_user')).one()
            assert actual == ('py08_stage5c_test','127.0.0.1',5433,'py08_stage5c_runtime')
            yield session
    py08_app.dependency_overrides[get_py08_db] = sessions
    py08_app.dependency_overrides[get_py08_clock] = lambda: lambda: NOW
    base = counts(admin)
    with TestClient(app, raise_server_exceptions=False) as client:
        state = dict(client=client, admin=admin, runtime=runtime, case=case, claim=claim, line=line, org=org,
            other_case=other_case, base=base)
        yield state
    py08_app.dependency_overrides.clear()
    py08_app.dependency_overrides.update(previous)


def body(state, **changes):
    return dict(claim_id=str(state['claim']), line_id=str(state['line']), negotiation_cycle_id='synthetic-cycle', **changes)


def assess(state, key='initial', data=None, actor=ACTOR, case=None):
    return state['client'].post(f"{PREFIX}/disputes/{case or state['case']}/assessments", json=data or body(state), headers=headers(f"{state['case']}:{key}",actor))


def monitor(state, **changes):
    return state['client'].get(f"{PREFIX}/disputes/{state['case']}/deadlines", params={**body(state), **changes}, headers=headers())


def delta(state):
    return tuple(a-b for a,b in zip(counts(state['admin']), state['base']))


def test_persistence_idempotency_cas_and_history(pg_api):
    s=pg_api
    first=assess(s)
    assert first.status_code==201, first.text
    original=first.json()
    assert assess(s).json()==original
    assert assess(s,key='competing').status_code==409
    revised=body(s, expected_head_digest=original['digest'])
    assert assess(s,data=revised).status_code==409
    second=assess(s,key='revision',data=revised)
    assert second.status_code==201, second.text
    assert second.json()['revision']==2
    assert assess(s,key='stale',data=revised).status_code==409
    assert s['client'].get(f"{PREFIX}/assessments/{original['assessment_id']}",headers=headers()).json()==original
    assert delta(s)==(2,2,2,1,2,2)


@pytest.mark.parametrize('field', ['claim_id','line_id','negotiation_cycle_id','dispute_id'])
def test_exact_scope_authorization(pg_api,field):
    s=pg_api
    data=body(s)
    if field=='dispute_id':
        result=assess(s,case=s['other_case'])
    else:
        data[field]='foreign-cycle' if field=='negotiation_cycle_id' else str(uuid4())
        result=assess(s,data=data)
    assert result.status_code==403, result.text
    assert delta(s)==(0,)*6


def test_authentication_revocation_and_py07_grants_do_not_confer_py08_access(pg_api):
    s=pg_api
    assert s['client'].post(f"{PREFIX}/disputes/{s['case']}/assessments",json=body(s)).status_code==401
    original=assess(s).json()
    assert s['client'].get(f"{PREFIX}/assessments/{original['assessment_id']}",headers=headers(actor='foreign')).status_code==404
    with s['admin'].begin() as c:
        c.execute(update(PY08AccessGrant).where(PY08AccessGrant.dispute_id==s['case']).values(active=False))
    assert assess(s).status_code==403
    assert monitor(s).status_code==403
    assert s['client'].get(f"{PREFIX}/assessments/{original['assessment_id']}",headers=headers()).status_code==404
    with Session(s['admin']) as session:
        assert session.scalar(select(PY07AccessGrant).where(PY07AccessGrant.dispute_id==s['case'])).active


@pytest.mark.parametrize('kind', ['same-key','different-keys','revisions'])
def test_concurrent_requests_and_cas(pg_api,kind):
    s=pg_api
    data=body(s)
    if kind=='revisions':
        original=assess(s).json()
        data=body(s,expected_head_digest=original['digest'])
    barrier=Barrier(2)
    def send(index):
        barrier.wait(timeout=10)
        return assess(s,key='retry' if kind=='same-key' else f'race-{index}',data=data)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,range(2)))
    assert sorted(r.status_code for r in results)==([201,201] if kind=='same-key' else [201,409]), [r.text for r in results]
    assert delta(s)==((2,2,2,1,2,2) if kind=='revisions' else (1,)*6)
    if kind=='same-key':
        assert results[0].json()==results[1].json()


@pytest.mark.parametrize('revision', [False,True])
def test_audit_insert_failure_rolls_back_every_record_and_head(pg_api,revision):
    s=pg_api
    data=body(s)
    if revision:
        original=assess(s).json()
        data=body(s,expected_head_digest=original['digest'])
    before=counts(s['admin'])
    def fail(*args):
        raise RuntimeError('synthetic-private-failure')
    event.listen(PY08AuditEvent,'before_insert',fail)
    try:
        result=assess(s,key='failure',data=data)
    finally:
        event.remove(PY08AuditEvent,'before_insert',fail)
    assert result.status_code==500 and 'synthetic-private-failure' not in result.text
    assert counts(s['admin'])==before
    if revision:
        assert monitor(s).json()[0]['assessment_id']==original['assessment_id']
    assert assess(s,key='failure',data=data).status_code==201


@pytest.mark.parametrize('model', [PY08Assessment,PY08DeadlineResult,PY08EventSnapshot,PY08AuditEvent])
@pytest.mark.parametrize('operation', ['UPDATE','DELETE','TRUNCATE'])
def test_database_immutability_even_with_owner_credentials(pg_api,model,operation):
    s=pg_api
    assert assess(s).status_code==201
    with s['admin'].connect() as c:
        with pytest.raises(DBAPIError,match='PY08 immutable record'):
            if operation=='TRUNCATE':
                c.exec_driver_sql(f'TRUNCATE pre_idr_payer.{model.__tablename__} CASCADE')
            else:
                primary=next(iter(model.__table__.primary_key))
                c.execute(delete(model) if operation=='DELETE' else update(model).values({primary.name:primary}))
        c.rollback()
    assert delta(s)==(1,)*6


@pytest.mark.parametrize('statement', [
    'UPDATE public.dispute_case SET workflow_side=workflow_side',
    'DELETE FROM public.dispute_claim',
    'CREATE TABLE public.py08_forbidden (id integer)',
    'CREATE TABLE pre_idr_payer.py08_forbidden (id integer)',
    'UPDATE pre_idr_payer.py08_access_grants SET active=true',
    'ALTER ROLE py08_stage5c_runtime SUPERUSER',
    'ALTER TABLE pre_idr_payer.py08_audit_events DISABLE TRIGGER ALL',
])
def test_restricted_database_credentials_reject_writes_ddl_and_escalation(pg_api,statement):
    with pg_api['runtime'].connect() as c:
        with pytest.raises(DBAPIError):
            c.exec_driver_sql(statement)
        c.rollback()


def test_grant_escalation_warning_confers_no_privileges(pg_api):
    # PostgreSQL permits a no-op GRANT with a warning for an existing grantee;
    # verify effective privileges and attempted DML, not merely SQL completion.
    with pg_api['runtime'].connect() as c:
        notices=[]
        driver=c.connection.driver_connection
        def notice(diag):
            notices.append(diag.message_primary)
        driver.add_notice_handler(notice)
        try:
            query=text("SELECT has_table_privilege(current_user,'public.dispute_case','UPDATE')")
            assert c.execute(query).scalar_one() is False
            c.exec_driver_sql('GRANT UPDATE ON public.dispute_case TO py08_stage5c_runtime')
            assert any('no privileges were granted' in message for message in notices)
            assert c.execute(query).scalar_one() is False
            with pytest.raises(DBAPIError) as failure:
                c.exec_driver_sql('UPDATE public.dispute_case SET workflow_side=workflow_side')
            assert failure.value.orig.sqlstate=='42501'
            c.rollback()
        finally:
            driver.remove_notice_handler(notice)


@pytest.mark.parametrize('when,status', [('2026-11-12T12:00:00+00:00','UPCOMING'),
    ('2026-11-13T12:00:00+00:00','DUE'),('2026-11-14T12:00:00+00:00','OVERDUE'),
    ('2026-11-14T07:30:00+00:00','DUE'),('2026-11-14T08:30:00+00:00','OVERDUE')])
def test_monitoring_timezone_lineage_and_read_only(pg_api,when,status):
    s=pg_api
    install_sources_and_policy()
    first=assess(s)
    assert first.status_code==201, first.text
    original=first.json()
    assert original['assessment']['deadline_results'][0]['calculated_due_date']=='2026-11-13'
    before=counts(s['admin'])
    py08_app.dependency_overrides[get_py08_clock]=lambda: lambda: datetime.fromisoformat(when)
    result=monitor(s)
    assert result.status_code==200,result.text
    item=result.json()[0]
    assert item['status']==status and item['lifecycle_status']=='PENDING' and item['requires_refresh']
    assert item['calendar_versions']==[{'calendar_id':'synthetic-calendar','version':'v1'}]
    assert item['rule_version']=='fixture-v1' and item['governance_digest']==original['governance_digest']
    assert item['assessment_digest']==original['digest']
    assert original['governing_timezone']=='America/Los_Angeles'
    with Session(s['admin']) as session:
        stored=session.get(PY08Assessment,UUID(original['assessment_id']))
        retained=session.get(PY08EventSnapshot,stored.id)
        assert 'synthetic-start-proof' in retained.preparation_snapshot
        assert 'synthetic-calendar' in stored.governance_snapshot
    assert counts(s['admin'])==before


@pytest.mark.parametrize('kind', ['inactive','incomplete','conflict','completed','late'])
def test_lifecycle_unknown_conflict_and_completion(pg_api,kind):
    s=pg_api
    if kind!='inactive':
        install_sources_and_policy(completeness=kind!='incomplete',conflicting=kind=='conflict',
            completion=date(2026,11,12) if kind=='completed' else date(2026,11,14) if kind=='late' else None)
    if kind in ('completed','late'):
        py08_app.dependency_overrides[get_py08_clock]=lambda: lambda: datetime(2026,11,15,12,tzinfo=timezone.utc)
    result=assess(s)
    assert result.status_code==201,result.text
    item=monitor(s).json()[0]
    expected='UNKNOWN' if kind in ('inactive','incomplete') else 'CONFLICT' if kind=='conflict' else 'COMPLETED'
    assert item['status']==expected
    if kind=='late':
        assert item['lifecycle_status']=='MISSED' and item['human_review_required']


@pytest.mark.parametrize('visibility,foreign,expected', [('PRIVATE',False,403),('SHARED',True,403),('SHARED',False,201)])
def test_evidence_visibility_and_historical_recheck(pg_api,visibility,foreign,expected):
    s=pg_api
    document=uuid4()
    with Session(s['admin']) as session:
        session.add(CanonicalDocument(document_id=document,dispute_id=s['other_case'] if foreign else s['case'],organization_id=s['org'],visibility=visibility))
        session.commit()
    def source(session,scope,now):
        return DeadlineSourceSnapshot(scope=scope,negotiation_events=[dict(record_id='synthetic-document',scope=scope,
            event_type='open_negotiation_start_date',event_date=now.date(),source_system='synthetic',source_reference='synthetic',evidence_references=[str(document)])])
    py08_app.dependency_overrides[get_py08_source_provider]=lambda: source
    result=assess(s)
    assert result.status_code==expected,result.text
    if expected==201:
        with s['admin'].begin() as c:
            c.execute(update(CanonicalDocument).where(CanonicalDocument.document_id==document).values(visibility='PRIVATE'))
        assert assess(s).status_code==403
        assert monitor(s).status_code==403
        assert s['client'].get(f"{PREFIX}/assessments/{result.json()['assessment_id']}",headers=headers()).status_code==403
    else:
        assert delta(s)==(0,)*6


def test_advisory_lock_and_grant_revocation_serialization(pg_api):
    s=pg_api
    started=Event()
    def revoke():
        with s['admin'].begin() as c:
            c.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
            started.set()
            with pytest.raises(DBAPIError) as failure:
                c.execute(update(PY08AccessGrant).where(PY08AccessGrant.dispute_id==s['case']).values(active=False))
            assert failure.value.orig.sqlstate=='55P03'
    with s['runtime'].connect() as holder:
        holder.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),{'key':f"py08/dispute/{s['case']}"})
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(revoke)
            assert started.wait(5)
            future.result(timeout=10)
        holder.rollback()
    with s['admin'].begin() as c:
        c.execute(update(PY08AccessGrant).where(PY08AccessGrant.dispute_id==s['case']).values(active=False))
    assert assess(s).status_code==403


def test_canonical_preservation_and_inconsistent_line_ownership(pg_api):
    s=pg_api
    other_claim,other_line=uuid4(),uuid4()
    with Session(s['admin']) as session:
        session.add(CanonicalClaim(dispute_claim_id=other_claim,dispute_id=s['case'],claim_number='synthetic-other'))
        session.flush()
        session.add(CanonicalLine(line_item_id=other_line,dispute_claim_id=other_claim,dispute_id=s['case'],line_number=2))
        session.flush()
        session.add(PY08AccessGrant(subject_reference=ACTOR,dispute_id=s['case'],claim_id=s['claim'],line_id=other_line,
            cycle_id='synthetic-cycle',scope_key=scope_key(s['claim'],other_line,'synthetic-cycle'),permission='deadline.assess',
            role='ASSESSOR',policy_reference='synthetic-misconfiguration',valid_until=NOW+timedelta(days=365),active=True))
        session.commit()
    def sources():
        with s['admin'].connect() as c:
            return {name:c.exec_driver_sql(f'SELECT row_to_json(t)::text FROM public.{name} t ORDER BY row_to_json(t)::text').scalars().all()
                for name in ('organization','dispute_case','dispute_claim','dispute_line_item','document')}
    before=sources()
    bad=body(s); bad['line_id']=str(other_line)
    assert assess(s,data=bad).status_code==422
    assert assess(s).status_code==201
    assert monitor(s).status_code==200
    assert sources()==before
