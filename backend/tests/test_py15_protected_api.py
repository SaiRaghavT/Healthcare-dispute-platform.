"""Protected PY-15 end-to-end operations on disposable SQLite and synthetic trusted providers."""
from datetime import timedelta
from uuid import UUID,uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func,event,text,update
from sqlalchemy.orm import Session

from py07_test_identity import configure_identity,create_access_token
from test_py15_storage_migrations import storage
from test_py15_rule_governance import trusted_stack,example,governed
import test_py13_rule_governance as source
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import NegotiationAssessmentRequest
from app.modules.payer_preidr.py07_canonical_models import (
    CanonicalDispute,CanonicalOrganization,CanonicalClaim,CanonicalLine,CanonicalDocument,
)
from app.modules.payer_preidr.py15_persistence_models import (
    PY15AccessGrant,PY15Assessment,PY15NegotiationSession,PY15NegotiationEvent,PY15AuditEvent,PY15Idempotency,
)
from app.modules.payer_preidr.py15_security import member_key
from app.modules.payer_preidr.py15_api_schemas import PY15_ROLE_PERMISSIONS
from app.modules.payer_preidr.py15_providers import NegotiationRuntime
from app.modules.payer_preidr import py15_api as api
from app.modules.payer_preidr.py15_db import get_py15_db

MAKER=source.SUBJECT
CHECKER='independent-reviewer'
SUPERVISOR='negotiation-supervisor'


def headers(subject=MAKER,key=None):
    result={'Authorization':'Bearer '+create_access_token(subject)}
    if key is not None:result['Idempotency-Key']=key
    return result


@pytest.fixture
def env(storage,governed,monkeypatch):
    configure_identity(monkeypatch)
    rows=governed['records']
    scope=governed['context'].scope
    with Session(storage) as session:
        session.add_all([
            CanonicalOrganization(organization_id=scope.caller_organization_id,organization_name='Synthetic payer',organization_type='PAYER',is_active=True),
            CanonicalOrganization(organization_id=rows.provider.provider_organization_id,organization_name='Synthetic provider',organization_type='PROVIDER',is_active=True)])
        session.flush()
        session.add(CanonicalDispute(dispute_id=scope.dispute_id,organization_id=scope.caller_organization_id,
            opposing_organization_id=rows.provider.provider_organization_id,organization_type='PAYER',
            opposing_organization_type='PROVIDER',workflow_side='PAYER',source_system=rows.disputes[0].source_system))
        session.flush()
        for c in rows.claims:session.add(CanonicalClaim(**c.model_dump()))
        session.flush()
        for line in rows.lines:session.add(CanonicalLine(**line.model_dump(),line_number=1))
        for doc in rows.documents:session.add(CanonicalDocument(**doc.model_dump()))
        session.flush()
        for actor,role in [(MAKER,'ASSESSOR'),(CHECKER,'REVIEWER'),(SUPERVISOR,'SUPERVISOR')]:
            for choice in scope.claims:
                for line in choice.line_ids:
                    for permission in PY15_ROLE_PERMISSIONS[role]:
                        session.add(PY15AccessGrant(subject_reference=actor,dispute_id=scope.dispute_id,
                            payer_organization_id=scope.caller_organization_id,claim_id=choice.claim_id,line_id=line,
                            cycle_id=scope.negotiation_cycle_id,member_key=member_key(choice.claim_id,line,scope.negotiation_cycle_id),
                            permission=permission,role=role,policy_reference='synthetic-role-policy',valid_until=source.NOW+timedelta(days=1),active=True))
        session.commit()
    state={'now':source.NOW,'deny_evidence':False,'deny_policy':False,'deny_provider':False,'runtime_missing':False}
    def db():
        with Session(storage,autoflush=False) as session:yield session
    def runtime(session,actor,actual_scope,identifier,now,body):
        if state['runtime_missing']:raise ValueError('synthetic unavailable source')
        request=NegotiationAssessmentRequest.model_validate({**governed['payload'],'assessment_id':identifier,
            'assessment_timestamp':now,'payer_entity_reference':str(actual_scope.caller_organization_id)})
        return NegotiationRuntime(request=request,context=governed['context'].model_copy(update={
            'subject_reference':actor,'scope':actual_scope,'evaluation_at':now}),
            governance=governed['governance'].model_copy(update={'evaluation_at':now}),registry=governed['registry'],
            **{k.lower().replace('-',''):v for k,v in governed['values'].items()})
    def provider(session,subject,src,reference,actual_scope,aid,pdigest,rdigest,now):
        return (not state['deny_provider'] and subject in {MAKER,CHECKER,SUPERVISOR}
            and actual_scope==scope and governed['auths'].get(src)==(reference,aid,pdigest,rdigest))
    def evidence(session,subject,actual_scope,refs,now):
        return not state['deny_evidence'] and subject in {MAKER,CHECKER,SUPERVISOR} and actual_scope==scope
    def policy(session,subject,actual_scope,digest,context_digest,now):
        return (not state['deny_policy'] and actual_scope==scope and subject in {MAKER,CHECKER,SUPERVISOR}
                and digest==governed['bundle'].digest)
    dependencies={get_py15_db:db,api.get_py15_clock:lambda:lambda:state['now'],
        api.get_py15_runtime_provider:lambda:runtime,api.get_py15_provider_verifier:lambda:provider,
        api.get_py15_evidence_provider:lambda:evidence,api.get_py15_policy_verifier:lambda:policy}
    api.py15_app.dependency_overrides.update(dependencies)
    with TestClient(api.py15_app,raise_server_exceptions=False) as client:
        yield dict(client=client,engine=storage,state=state,governed=governed,scope=scope)
    api.py15_app.dependency_overrides.clear()


def assess(env,key='assess-1',**changes):
    scope=env['scope']
    data=dict(claims=[c.model_dump(mode='json') for c in scope.claims],negotiation_cycle_id=scope.negotiation_cycle_id,
              correlation_id='py15-api-test')
    data.update(changes)
    return env['client'].post(f'/disputes/{scope.dispute_id}/assessments',json=data,headers=headers(key=key))


def setup_session(env):
    response=assess(env)
    assert response.status_code==201,response.text
    assessment=response.json()
    response=env['client'].post(f"/disputes/{env['scope'].dispute_id}/sessions",json={
        'assessment_id':assessment['assessment_id'],'assessment_digest':assessment['digest']},headers=headers(key='session-1'))
    assert response.status_code==201,response.text
    return assessment,response.json()


def command(assessment,event,**extra):
    return dict(expected_revision=event['revision'],expected_digest=event['digest'],assessment_digest=assessment['digest'],
        rationale='Reviewed synthetic observation',evidence_references=[str(source.DOC_SHARED)],**extra)


def post(env,event,path,body,actor=MAKER,key=None):
    return env['client'].post(f"/sessions/{event['session_id']}/{path}",json=body,
        headers=headers(actor,key or str(uuid4())))


def test_assessment_creation_retrieval_policy_storage_and_idempotency(env):
    response=assess(env)
    assert response.status_code==201,response.text
    view=response.json()
    assert view['selection_status']=='SELECTED' and view['assessment']['strategy']=='NEGOTIATE'
    assert view['assessment']['execution_authorized'] is False
    assert assess(env).json()==view
    assert assess(env,correlation_id='changed').status_code==409
    assert env['client'].get('/assessments/'+view['assessment_id'],headers=headers()).json()==view
    assert env['client'].get(f"/disputes/{env['scope'].dispute_id}/audit-events",headers=headers(SUPERVISOR)).status_code==200


def test_round_offer_independent_approval_communication_outcome_and_history(env):
    a,e=setup_session(env)
    response=post(env,e,'rounds',command(a,e,round_id='r1',round_number=1))
    assert response.status_code==201,response.text
    e=response.json()
    response=post(env,e,'offers',command(a,e,round_id='r1',round_number=1,
        amount={'proposed_amount':'20.12345678901234567890123456789012345678','currency':'USD'}))
    assert response.status_code==201,response.text
    offer=response.json()
    response=post(env,offer,'decisions',command(a,offer,target_event_id=offer['id'],decision='APPROVE'),actor=CHECKER)
    assert response.status_code==201,response.text
    e=response.json()
    assert e['details']['human_decision_only'] is True and e['execution_authorized'] is False
    response=post(env,e,'communications',command(a,e,round_id='r1',round_number=1,
        direction='OUTBOUND_DRAFT',communication_reference='synthetic-draft'))
    assert response.status_code==201,response.text
    e=response.json()
    assert e['send_authorized'] is False
    response=post(env,e,'outcomes',command(a,e,outcome='CLOSED',external_reference='human-observation'))
    assert response.status_code==201,response.text
    e=response.json()
    assert post(env,e,'rounds',command(a,e,round_id='r2',round_number=2)).status_code==409
    response=env['client'].get(f"/sessions/{e['session_id']}/history",headers=headers(CHECKER))
    assert response.status_code==200 and len(response.json())==6
    assert response.json()[2]['body']['amount']['proposed_amount']=='20.12345678901234567890123456789012345678'
    response=env['client'].get(f"/sessions/{e['session_id']}/communications",headers=headers(CHECKER))
    assert response.status_code==200 and len(response.json())==1
    assert response.json()[0]['send_authorized'] is False


@pytest.mark.parametrize('mode',['no_token','bad_token','outsider','reviewer_write','no_runtime','no_evidence','no_policy','no_provider'])
def test_authentication_authorization_and_missing_authority_fail_closed(env,mode):
    scope=env['scope']
    data=dict(claims=[c.model_dump(mode='json') for c in scope.claims],negotiation_cycle_id=scope.negotiation_cycle_id,correlation_id='corr')
    auth=headers(key='denied')
    expected=404
    if mode=='no_token':auth={'Idempotency-Key':'denied'};expected=401
    elif mode=='bad_token':auth={'Authorization':'Bearer bad','Idempotency-Key':'denied'};expected=401
    elif mode=='outsider':auth=headers('outsider',key='denied')
    elif mode=='reviewer_write':auth=headers(CHECKER,key='denied')
    else:
        env['state'][{'no_runtime':'runtime_missing','no_evidence':'deny_evidence','no_policy':'deny_policy','no_provider':'deny_provider'}[mode]]=True
        expected=503 if mode=='no_runtime' else 403 if mode=='no_evidence' else 201
    response=env['client'].post(f'/disputes/{scope.dispute_id}/assessments',json=data,headers=auth)
    assert response.status_code==expected,response.text
    if response.status_code==201:
        assert response.json()['assessment']['strategy']=='NO_RECOMMENDATION'


def test_cas_replay_round_limits_and_maker_checker(env):
    a,e=setup_session(env)
    body=command(a,e,round_id='r1',round_number=1)
    response=post(env,e,'rounds',body,key='round-key')
    assert response.status_code==201,response.text
    r=response.json()
    assert post(env,e,'rounds',body,key='round-key').json()==r
    assert post(env,e,'rounds',body).status_code==409
    response=post(env,r,'offers',command(a,r,round_id='r1',round_number=1,amount={'proposed_amount':'999','currency':'USD'}))
    assert response.status_code==409,response.text
    response=post(env,r,'offers',command(a,r,round_id='r1',round_number=1,amount={'proposed_amount':'20','currency':'USD'}))
    assert response.status_code==201,response.text
    offer=response.json()
    # Give the maker the checker permission, proving the independent identity rule still blocks self-approval.
    with Session(env['engine']) as s:
        grant=s.scalar(select(PY15AccessGrant).where(PY15AccessGrant.subject_reference==CHECKER,PY15AccessGrant.permission=='decision.record'))
        s.add(PY15AccessGrant(**{c.name:getattr(grant,c.name) for c in PY15AccessGrant.__table__.columns
             if c.name not in {'subject_reference','role'}},subject_reference=MAKER,role='SUPERVISOR'))
        s.commit()
    response=post(env,offer,'decisions',command(a,offer,target_event_id=offer['id'],decision='APPROVE'))
    assert response.status_code==403,response.text


def test_counteroffer_concession_currency_and_approval_controls(env):
    a,e=setup_session(env)
    r=post(env,e,'rounds',command(a,e,round_id='r1',round_number=1))
    assert r.status_code==201,r.text
    e=r.json()
    r=post(env,e,'counteroffers',command(a,e,counteroffer=dict(provider_counteroffer='90',previous_payer_offer='20',
        currency='USD',round_id='r1',round_number=1,timestamp=source.NOW.isoformat())))
    assert r.status_code==201,r.text
    e=r.json()
    r=post(env,e,'concessions',command(a,e,round_id='r1',round_number=1,concession={'proposed_amount':'500','currency':'USD'}))
    assert r.status_code==201,r.text
    e=r.json()
    assert e['details']['concession_assessment']['permitted'] is False
    assert post(env,e,'decisions',command(a,e,target_event_id=e['id'],decision='APPROVE'),actor=CHECKER).status_code==409


@pytest.mark.parametrize('mode',['grant','evidence','provider','policy','expired'])
def test_current_authority_rechecked_on_mutation_and_replay(env,mode):
    a,e=setup_session(env)
    body=command(a,e,round_id='r1',round_number=1)
    response=post(env,e,'rounds',body,key='original-round')
    assert response.status_code==201,response.text
    if mode=='grant':
        with Session(env['engine']) as s:
            s.execute(update(PY15AccessGrant).where(PY15AccessGrant.subject_reference==MAKER).values(active=False))
            s.commit()
    elif mode=='expired':env['state']['now']=source.NOW+timedelta(hours=3)
    else:env['state']['deny_'+mode]=True
    response=post(env,e,'rounds',body,key='original-round')
    assert response.status_code in {403,404,409,503},response.text


def test_rollback_is_atomic_when_audit_append_fails(env):
    a,e=setup_session(env)
    tables=(PY15NegotiationEvent,PY15AuditEvent,PY15Idempotency)
    with Session(env['engine']) as session:
        before=[session.scalar(select(func.count()).select_from(t)) for t in tables]
    def fail_audit(conn,cursor,statement,*args):
        if statement.lstrip().upper().startswith('INSERT') and 'PY15_AUDIT_EVENTS' in statement.upper():
            raise RuntimeError('synthetic audit failure')
    event.listen(env['engine'],'before_cursor_execute',fail_audit)
    body=command(a,e,round_id='r1',round_number=1)
    try:
        response=post(env,e,'rounds',body,key='rollback-key')
        assert response.status_code==500,response.text
    finally:event.remove(env['engine'],'before_cursor_execute',fail_audit)
    with Session(env['engine']) as session:
        assert [session.scalar(select(func.count()).select_from(t)) for t in tables]==before
        head=session.get(PY15NegotiationSession,UUID(e['session_id']))
        assert (head.revision,head.digest)==(e['revision'],e['digest'])
    assert post(env,e,'rounds',body,key='rollback-key').status_code==201


@pytest.mark.parametrize('table,column',[
    ('py15_policy_bundles','state'),('py15_release_records','bundle_digest'),('py15_assessments','actor_reference'),
    ('py15_scope_members','scope_key'),('py15_evaluation_snapshots','audit_snapshot'),
    ('py15_audit_events','operation'),('py15_idempotency','operation'),
])
def test_immutable_storage_rejects_sql_updates_and_deletes(env,table,column):
    response=assess(env)
    assert response.status_code==201,response.text
    from sqlalchemy.exc import DBAPIError
    with env['engine'].connect() as conn:
        for sql in [f'UPDATE {table} SET {column}={column}',f'DELETE FROM {table}']:
            with pytest.raises(DBAPIError):conn.exec_driver_sql(sql)
            conn.rollback()


@pytest.mark.parametrize('kind',['assessment_column','event_column','session_head','evaluation_snapshot'])
def test_tampering_fails_closed_even_if_database_guards_are_removed(env,kind):
    a,e=setup_session(env)
    from app.modules.payer_preidr.py15_persistence_models import PY15EvaluationSnapshotRecord
    with env['engine'].begin() as conn:
        if kind=='assessment_column':
            conn.exec_driver_sql('DROP TRIGGER py15_assessments_update')
            conn.exec_driver_sql("UPDATE py15_assessments SET actor_reference='tampered'")
        elif kind=='event_column':
            conn.exec_driver_sql('DROP TRIGGER py15_negotiation_events_update')
            conn.exec_driver_sql("UPDATE py15_negotiation_events SET actor_reference='tampered'")
        elif kind=='session_head':
            conn.exec_driver_sql("UPDATE py15_negotiation_sessions SET digest='tampered'")
        else:
            conn.exec_driver_sql('DROP TRIGGER py15_evaluation_snapshots_update')
            conn.exec_driver_sql("UPDATE py15_evaluation_snapshots SET audit_snapshot='tampered'")
    response=env['client'].get(f"/sessions/{e['session_id']}/history",headers=headers())
    assert response.status_code==503,response.text
    assert post(env,e,'rounds',command(a,e,round_id='r1',round_number=1)).status_code==503


def test_concurrent_session_cas_has_one_winner(env):
    from concurrent.futures import ThreadPoolExecutor
    a,e=setup_session(env)
    body=command(a,e,round_id='r1',round_number=1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda key:post(env,e,'rounds',body,key=key),['parallel-1','parallel-2']))
    assert sorted(r.status_code for r in responses)==[201,409],[r.text for r in responses]
    with Session(env['engine']) as session:
        assert session.scalar(select(func.count()).select_from(PY15NegotiationEvent))==2


@pytest.mark.parametrize('kind',['payer','member','cycle','expired','role'])
def test_cross_payer_member_cycle_and_grant_constraints(env,kind):
    response=assess(env)
    assert response.status_code==201,response.text
    with Session(env['engine']) as session:
        if kind=='payer':
            org=session.get(CanonicalOrganization,env['scope'].caller_organization_id)
            org.is_active=False
        else:
            values={'member':{'member_key':'0'*64},'cycle':{'cycle_id':'other-cycle'},
                    'expired':{'valid_until':source.NOW},'role':{'role':'GRANT_ADMIN'}}[kind]
            session.execute(update(PY15AccessGrant).where(PY15AccessGrant.subject_reference==MAKER).values(**values))
        session.commit()
    response=env['client'].get('/assessments/'+response.json()['assessment_id'],headers=headers())
    assert response.status_code==404,response.text


def change_authority(env,**changes):
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_json,restore_snapshot
    from app.modules.payer_preidr.agents.py15_negotiation_strategy.governance_schemas import NegotiationPolicyRegistry
    from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import PY15Config
    state=env['governed']
    bundle=state['bundle']
    config=restore_snapshot(bundle.config_snapshot)
    for group in ('offer_range_rules','concession_rules'):
        for rule in config[group]:rule['financial_authority'].update(changes)
    bundle=bundle.model_copy(update={'config_snapshot':snapshot_json(PY15Config.model_validate(config))})
    registry=NegotiationPolicyRegistry(version='synthetic-authority-change',bundles=(bundle,))
    governance=state['governance']
    release=governance.release_records[0].model_copy(update={'bundle_digest':bundle.digest})
    state.update(bundle=bundle,registry=registry,governance=governance.model_copy(update={
        'expected_registry_digest':registry.digest,'released_bundle_digests':frozenset({bundle.digest}),
        'release_records':(release,)}))


@pytest.mark.parametrize('kind',['expired','insufficient'])
def test_expired_or_insufficient_financial_authority_blocks_offer(env,kind):
    changes={'effective_to':source.NOW.date()-timedelta(days=1)} if kind=='expired' else {'maximum_offer_amount':'10'}
    change_authority(env,**changes)
    a,e=setup_session(env)
    if kind=='expired':assert a['assessment']['offer_range']['status']=='UNAVAILABLE'
    else:assert a['assessment']['offer_range']['maximum']=='10.00'
    response=post(env,e,'rounds',command(a,e,round_id='r1',round_number=1))
    assert response.status_code==201,response.text
    e=response.json()
    response=post(env,e,'offers',command(a,e,round_id='r1',round_number=1,
        amount={'proposed_amount':'20','currency':'USD'}))
    assert response.status_code==409,response.text
    assert response.json()['error']['code']=='offer_outside_current_policy_or_authority'


def test_published_policy_version_cannot_be_redefined_across_assessments(env):
    first=assess(env)
    assert first.status_code==201,first.text
    second=assess(env,key='same-policy-next-assessment',expected_head_revision=1,expected_head_digest=first.json()['digest'])
    assert second.status_code==201,second.text
    change_authority(env,maximum_offer_amount='10')
    response=assess(env,key='changed-policy-version',expected_head_revision=2,expected_head_digest=second.json()['digest'])
    assert response.status_code==409,response.text
    assert response.json()['error']['code']=='immutable_policy_version_conflict'
    with Session(env['engine']) as session:
        assert session.scalar(select(func.count()).select_from(PY15Assessment))==2


def test_evidence_expiring_during_assessment_cannot_commit_actionable_result(env):
    original=api.py15_app.dependency_overrides[api.get_py15_policy_verifier]()
    calls=[]
    def verifier(*args):
        calls.append(args)
        result=original(*args)
        if len(calls)==2:env['state']['now']=source.NOW+timedelta(hours=3)
        return result
    api.py15_app.dependency_overrides[api.get_py15_policy_verifier]=lambda:verifier
    response=assess(env)
    assert response.status_code in {403,404,409,503},response.text
    with Session(env['engine']) as session:
        assert session.scalar(select(func.count()).select_from(PY15Assessment))==0


def test_checker_grant_expiring_during_approval_rolls_back_decision(env):
    a,e=setup_session(env)
    e=post(env,e,'rounds',command(a,e,round_id='r1',round_number=1)).json()
    response=post(env,e,'offers',command(a,e,round_id='r1',round_number=1,
        amount={'proposed_amount':'20','currency':'USD'}))
    assert response.status_code==201,response.text
    offer=response.json()
    with Session(env['engine']) as session:
        session.execute(update(PY15AccessGrant).where(PY15AccessGrant.subject_reference==CHECKER)
            .values(valid_until=source.NOW+timedelta(seconds=10)))
        session.commit()
    original=api.py15_app.dependency_overrides[api.get_py15_policy_verifier]()
    calls=[]
    def verifier(*args):
        calls.append(args)
        result=original(*args)
        if len(calls)==2:env['state']['now']=source.NOW+timedelta(minutes=1)
        return result
    api.py15_app.dependency_overrides[api.get_py15_policy_verifier]=lambda:verifier
    response=post(env,offer,'decisions',command(a,offer,target_event_id=offer['id'],decision='APPROVE'),actor=CHECKER)
    assert response.status_code in {403,404,409,503},response.text
    with Session(env['engine']) as session:
        assert session.scalar(select(func.count()).select_from(PY15NegotiationEvent)
            .where(PY15NegotiationEvent.event_type=='HUMAN_DECISION'))==0


def test_grant_expiring_during_snapshot_read_is_reauthorized_before_return(env,monkeypatch):
    response=assess(env)
    assert response.status_code==201,response.text
    identifier=response.json()['assessment_id']
    with Session(env['engine']) as session:
        session.execute(update(PY15AccessGrant).where(PY15AccessGrant.subject_reference==MAKER,
            PY15AccessGrant.permission=='assessment.read').values(valid_until=source.NOW+timedelta(seconds=10)))
        session.commit()
    from app.modules.payer_preidr import py15_persistence_service as service
    original=service.verify_negotiation_evaluation_replay
    def verified_then_expired(snapshot):
        value=original(snapshot)
        env['state']['now']=source.NOW+timedelta(minutes=1)
        return value
    monkeypatch.setattr(service,'verify_negotiation_evaluation_replay',verified_then_expired)
    response=env['client'].get('/assessments/'+identifier,headers=headers())
    assert response.status_code==404,response.text


def test_assessment_replay_cannot_return_old_strategy_after_upstream_expiry(env):
    response=assess(env,key='stable-assessment-key')
    assert response.status_code==201,response.text
    assert response.json()['selection_status']=='SELECTED'
    env['state']['now']=source.NOW+timedelta(hours=3)
    response=assess(env,key='stable-assessment-key')
    assert response.status_code in {403,404,409,503},response.text
