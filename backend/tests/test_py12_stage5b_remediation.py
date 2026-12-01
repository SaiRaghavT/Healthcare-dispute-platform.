"""Synthetic regression and transaction tests; migrated disposable SQLite only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update, func, event, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError
from fastapi import HTTPException

from app.modules.payer_preidr.py12_persistence_models import (
    PY12AccessGrant, PY12Assessment, PY12AssessmentHead, PY12AuditEvent,
    PY12EvaluationSnapshotRecord, PY12FinancialReleaseRecord, PY12Idempotency,
    PY12Review, PY12ReviewRevision, PY12RuleBundleRecord, PY12ScopeMember, PY12UpstreamPin,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import restore_snapshot
from test_py12_protected_api import env, _auth, _body, DISPUTE_1, DISPUTE_2, NOW, DOC_SHARED

MODELS=(PY12Assessment,PY12AssessmentHead,PY12EvaluationSnapshotRecord,PY12ScopeMember,
    PY12UpstreamPin,PY12Review,PY12ReviewRevision,PY12Idempotency,PY12AuditEvent,
    PY12RuleBundleRecord,PY12FinancialReleaseRecord)


def install_runtime(state):
    from test_py12_protected_api import _governed_bundle_and_policy, ORG_PAYER_1
    from app.modules.payer_preidr.py12_providers import FinancialRuntime
    from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialAssessmentRequest
    from app.modules.payer_preidr.agents.py12_financial_exposure.integration_schemas import TrustedFinancialContext
    def provider(session,actor,scope,identifier,evaluation_at,checked_at,body):
        registry,governance=_governed_bundle_and_policy(scope,evaluation_at)
        request=FinancialAssessmentRequest(dispute_id=str(DISPUTE_1),assessment_id=identifier,
            correlation_id=body.correlation_id,assessment_timestamp=evaluation_at,payer_entity_reference=str(ORG_PAYER_1),
            financials=dict(currency='USD',initial_payment=dict(entry_id='verified-payment',amount='200.00',currency='USD',
                source_reference=str(DOC_SHARED))),scenarios=[s.model_dump(mode='python') for s in body.scenarios])
        return FinancialRuntime(request=request,context=TrustedFinancialContext(scope=scope,evaluation_at=evaluation_at),
            governance=governance,registry=registry)
    state['runtime']=provider


def counts(engine):
    with Session(engine) as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in MODELS)


def assess(client,key='assessment',**changes):
    body=_body()
    body.update(changes)
    return client.post(f'/disputes/{DISPUTE_1}/assessments',json=body,
        headers={**_auth('assessor-1'),'Idempotency-Key':key})


def review(client,assessment,key='review'):
    return client.post(f"/assessments/{assessment['assessment_id']}/reviews",
        json={'expected_assessment_digest':assessment['digest']},headers={**_auth('reviewer-1'),'Idempotency-Key':key})


def transition(client,package,key='transition',action='START'):
    return client.post(f"/reviews/{package['review_id']}/transitions",json=dict(
        expected_revision=package['revision'],expected_package_digest=package['package_digest'],
        assessment_digest=package['assessment_digest'],action=action,rationale='Synthetic independent financial review',
        evidence_references=['synthetic-review-evidence']),headers={**_auth('reviewer-1'),'Idempotency-Key':key})


def revoke(engine,subject,permission):
    with Session(engine) as session:
        session.execute(update(PY12AccessGrant).where(PY12AccessGrant.subject_reference==subject,
            PY12AccessGrant.permission==permission).values(active=False))
        session.commit()


def test_aggregate_paid_amount_never_creates_payment_event(env):
    client,engine,_=env
    response=assess(client)
    assert response.status_code==201,response.text
    view=response.json()
    assert view['assessment']['current_payment_total'] is None
    assert view['summary']['claims'][0]['paid_amount']=='200.00'
    with Session(engine) as session:
        snap=session.get(PY12EvaluationSnapshotRecord,UUID(view['assessment_id']))
        audit=restore_snapshot(snap.audit_snapshot)
        original=restore_snapshot(audit['input_snapshot'])
        assert original['financials']['initial_payment'] is None
        assert not original['financials']['additional_payments']
        assert 'CANONICAL-PAID' not in snap.audit_snapshot


@pytest.mark.parametrize('prepare,permission',[(False,'assessment.read'),(True,'assessment.read'),(True,'review.read'),(True,'review.create')])
def test_create_assessment_requires_complete_permission_matrix(env,prepare,permission):
    client,engine,_=env
    revoke(engine,'assessor-1',permission)
    before=counts(engine)
    assert assess(client,prepare_review=prepare).status_code==403
    assert counts(engine)==before


@pytest.mark.parametrize('permission',['assessment.read','review.read','review.create'])
def test_create_review_requires_all_three_permissions(env,permission):
    client,engine,_=env
    assessment=assess(client).json()
    revoke(engine,'reviewer-1',permission)
    assert review(client,assessment).status_code in {403,404}


def test_read_review_requires_assessment_read_too(env):
    client,engine,_=env
    package=review(client,assess(client).json()).json()
    revoke(engine,'reviewer-1','assessment.read')
    assert client.get('/reviews/'+package['review_id'],headers=_auth('reviewer-1')).status_code==404


def test_unauthorized_listing_is_concealed_but_authorized_empty_is_readable(env):
    client,_,_=env
    assert client.get(f'/disputes/{DISPUTE_1}/assessments',headers=_auth('reviewer-1')).json()==[]
    assert client.get(f'/disputes/{DISPUTE_2}/assessments',headers=_auth('reviewer-1')).status_code==404


def test_prepared_review_is_discoverable_and_retry_stable(env):
    client,_,_=env
    response=assess(client,prepare_review=True)
    assert response.status_code==201,response.text
    view=response.json()
    assert view['review_id']
    assert assess(client,prepare_review=True).json()==view
    assert client.get('/reviews/'+view['review_id'],headers=_auth('reviewer-1')).status_code==200
    duplicate=review(client,view,'different-key')
    assert duplicate.status_code==409
    assert duplicate.json()['error']['review_id']==view['review_id']


def test_final_review_check_reauthorizes_original_assessment_evidence(env):
    client,engine,state=env
    install_runtime(state)
    package=review(client,assess(client).json()).json()
    before=counts(engine)
    calls=[]
    def visibility(session,actor,scope,refs,now):
        calls.append(refs)
        # Initial assessment evidence check succeeds; revoke just those source
        # refs before the final check. Review-observation evidence stays visible.
        return len(calls)==1 or refs==frozenset({'synthetic-review-evidence'})
    state['evidence']=visibility
    response=transition(client,package)
    assert response.status_code==403,response.text
    assert counts(engine)==before


@pytest.mark.parametrize('failure',['assessment_insert','audit_insert','commit'])
def test_assessment_failure_rolls_back_all_state(env,monkeypatch,failure):
    client,engine,_=env
    monkeypatch.setattr(client._transport,'raise_server_exceptions',False)
    before=counts(engine)
    def fail(*args,**kwargs): raise RuntimeError('synthetic transaction failure')
    target=PY12Assessment if failure=='assessment_insert' else PY12AuditEvent
    if failure=='commit': monkeypatch.setattr(Session,'commit',fail)
    else: event.listen(target,'before_insert',fail)
    try:
        response=assess(client,prepare_review=True)
        assert response.status_code==500
        assert counts(engine)==before
    finally:
        if failure!='commit': event.remove(target,'before_insert',fail)


@pytest.mark.parametrize('failure',['revision_insert','audit_insert','commit'])
def test_review_failure_rolls_back_head_history_and_idempotency(env,monkeypatch,failure):
    client,engine,_=env
    monkeypatch.setattr(client._transport,'raise_server_exceptions',False)
    package=review(client,assess(client).json()).json()
    before=counts(engine)
    def fail(*args,**kwargs): raise RuntimeError('synthetic review failure')
    target=PY12ReviewRevision if failure=='revision_insert' else PY12AuditEvent
    if failure=='commit': monkeypatch.setattr(Session,'commit',fail)
    else: event.listen(target,'before_insert',fail)
    try:
        assert transition(client,package).status_code==500
        assert counts(engine)==before
        assert client.get('/reviews/'+package['review_id'],headers=_auth('reviewer-1')).json()['revision']==0
    finally:
        if failure!='commit': event.remove(target,'before_insert',fail)


@pytest.mark.parametrize('same_key',[False,True])
def test_concurrent_assessment_cas_and_replay_are_atomic(env,same_key):
    client,engine,_=env
    barrier=Barrier(2)
    def worker(index):
        barrier.wait(timeout=10)
        return assess(client,'same' if same_key else str(index))
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(worker,range(2)))
    assert sorted(r.status_code for r in results)==([201,201] if same_key else [201,409])
    if same_key: assert results[0].json()==results[1].json()
    assert counts(engine)[0]==1


def test_concurrent_review_cas_has_one_winner(env):
    client,engine,_=env
    package=review(client,assess(client).json()).json()
    barrier=Barrier(2)
    def worker(index):
        barrier.wait(timeout=10)
        return transition(client,package,str(index)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(worker,range(2)))
    assert sorted(results)==[200,409]
    assert counts(engine)[6]==2


def test_grant_changes_have_assessment_independent_immutable_audit(env):
    _,engine,_=env
    with Session(engine) as session:
        rows=session.scalars(select(PY12AuditEvent).where(PY12AuditEvent.operation.like('grant.%'))).all()
        assert rows and all(row.assessment_id is None for row in rows)
        from app.modules.payer_preidr.py12_grant_audit import verify_grant_audit_event
        assert all(verify_grant_audit_event(row) for row in rows)


def grant_scope():
    from app.modules.payer_preidr.py12_api_schemas import AssessFinancialBody
    from app.modules.payer_preidr.py12_persistence_service import canonical_scope
    return canonical_scope(DISPUTE_1,AssessFinancialBody.model_validate(_body()).claims)


def grant_change(engine,body,key,actor='grant-admin-1',clock=lambda:NOW):
    from app.modules.payer_preidr.py12_grant_service import change_access_grant
    with Session(engine,autoflush=False) as session:
        return change_access_grant(session,actor,grant_scope(),body,key,clock)


def grant_body(**changes):
    result=dict(action='create',subject_reference='new-synthetic-assessor',permission='assessment.read',
        role='ASSESSOR',policy_reference='synthetic-authorized-policy',valid_until=NOW+timedelta(days=1))
    result.update(changes)
    return result


def test_grant_lifecycle_audit_cas_and_idempotency(env):
    _,engine,_=env
    create_body=grant_body(valid_until=(NOW+timedelta(days=1)).astimezone(timezone(timedelta(hours=5,minutes=30))))
    created=grant_change(engine,create_body,'grant-create')
    before=counts(engine)
    assert grant_change(engine,create_body,'grant-create')==created
    assert counts(engine)==before
    modified=grant_change(engine,grant_body(action='modify',role='REVIEWER',expected_digest=created['grant_digest']),'grant-modify')
    with pytest.raises(HTTPException) as failure:
        grant_change(engine,grant_body(action='modify',expected_digest=created['grant_digest']),'stale-grant')
    assert failure.value.status_code==409
    revoked=grant_change(engine,dict(action='revoke',subject_reference='new-synthetic-assessor',permission='assessment.read',
        expected_digest=modified['grant_digest']),'grant-revoke')
    assert revoked['grant']['active'] is False
    from app.modules.payer_preidr.py12_grant_audit import verify_grant_audit_event
    with Session(engine) as session:
        rows=session.scalars(select(PY12AuditEvent).where(PY12AuditEvent.operation.in_(['grant.create','grant.modify','grant.revoke']))).all()
        assert len(rows)==3
        for row in rows:
            payload=verify_grant_audit_event(row)
            assert row.actor_reference=='grant-admin-1' and row.assessment_id is None
            assert payload['target_subject']=='new-synthetic-assessor' and payload['scope']['dispute_id']==DISPUTE_1
            from copy import copy
            tampered=copy(row)
            tampered.operation='grant.invalid_action'
            with pytest.raises(ValueError): verify_grant_audit_event(tampered)


def test_expiry_is_fail_closed_and_explicitly_audited(env):
    client,engine,_=env
    from app.modules.payer_preidr.py12_grant_service import grant_snapshot
    from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
    with Session(engine) as session:
        row=session.scalar(select(PY12AccessGrant).where(PY12AccessGrant.subject_reference=='expired-user',PY12AccessGrant.permission=='assessment.read'))
        digest=snapshot_digest(grant_snapshot(row))
    result=grant_change(engine,dict(action='expire',subject_reference='expired-user',permission='assessment.read',expected_digest=digest),'expire')
    assert not result['grant']['active']
    assert client.get(f'/disputes/{DISPUTE_1}/assessments',headers=_auth('expired-user')).status_code==404
    with Session(engine) as session:
        row=session.scalar(select(PY12AuditEvent).where(PY12AuditEvent.operation=='grant.expire'))
        assert row is not None and row.assessment_id is None


@pytest.mark.parametrize('actor',['assessor-1','reviewer-1','supervisor-1','expired-user','revoked-user'])
def test_financial_roles_cannot_administer_grants(env,actor):
    _,engine,_=env
    before=counts(engine)
    with pytest.raises(HTTPException) as failure: grant_change(engine,grant_body(),'denied',actor=actor)
    assert failure.value.status_code==403
    assert counts(engine)==before


def test_grant_admin_cannot_self_provision_or_escalate_permission(env):
    _,engine,_=env
    with pytest.raises(HTTPException) as failure:
        grant_change(engine,grant_body(subject_reference='grant-admin-1'),'self')
    assert failure.value.status_code==403
    from pydantic import ValidationError
    with pytest.raises(ValidationError): grant_change(engine,grant_body(role='REVIEWER',permission='assessment.execute'),'invalid-capability')


@pytest.mark.parametrize('operation',['UPDATE','DELETE'])
def test_assessment_independent_grant_audit_is_immutable(env,operation):
    _,engine,_=env
    with Session(engine) as session:
        statement="UPDATE pre_idr_payer.py12_audit_events SET operation='grant.forged'" if operation=='UPDATE' else 'DELETE FROM pre_idr_payer.py12_audit_events'
        with pytest.raises(DBAPIError,match='immutable'):
            session.execute(text(statement.replace('pre_idr_payer.','')))
        session.rollback()


def test_raw_database_grant_modify_revoke_and_delete_are_audited(env):
    _,engine,_=env
    from sqlalchemy import delete
    from app.modules.payer_preidr.py12_grant_audit import verify_grant_audit_event
    predicate=(PY12AccessGrant.subject_reference=='assessor-1',PY12AccessGrant.permission=='assessment.read')
    with Session(engine) as session:
        session.execute(update(PY12AccessGrant).where(*predicate).values(policy_reference='updated-synthetic-policy'))
        session.execute(update(PY12AccessGrant).where(*predicate).values(active=False))
        session.execute(delete(PY12AccessGrant).where(*predicate))
        session.commit()
        rows=session.scalars(select(PY12AuditEvent).where(PY12AuditEvent.operation.in_([
            'grant.database_modify','grant.database_revoke','grant.database_delete']))).all()
        assert len(rows)==3
        for row in rows: assert verify_grant_audit_event(row)['before']['subject_reference']=='assessor-1'


def test_failed_grant_audit_rolls_back_the_grant_mutation(env):
    _,engine,_=env
    before=counts(engine)
    def fail(*args,**kwargs): raise RuntimeError('synthetic grant audit failure')
    event.listen(PY12AuditEvent,'before_insert',fail)
    try:
        with pytest.raises(RuntimeError,match='grant audit failure'): grant_change(engine,grant_body(),'failed-audit')
    finally:
        event.remove(PY12AuditEvent,'before_insert',fail)
    assert counts(engine)==before
    with Session(engine) as session:
        assert session.scalar(select(PY12AccessGrant).where(PY12AccessGrant.subject_reference=='new-synthetic-assessor')) is None


def test_grant_audit_detects_tampered_actor_timestamp_and_payload(env):
    _,engine,_=env
    from copy import copy
    from app.modules.payer_preidr.py12_grant_audit import verify_grant_audit_event
    with Session(engine) as session:
        original=session.scalar(select(PY12AuditEvent).where(PY12AuditEvent.operation=='grant.database_create'))
        for field,value in [('actor_reference','forged'),('occurred_at',NOW),('payload_snapshot','{}'),('payload_digest','0'*64)]:
            row=copy(original)
            setattr(row,field,value)
            with pytest.raises(ValueError): verify_grant_audit_event(row)


@pytest.mark.parametrize('field,value',[('audit_snapshot','not a serialized snapshot'),('audit_digest','0'*64),('canonical_digest','1'*64)])
def test_corrupt_evaluation_fails_closed_on_review(env,field,value):
    client,engine,_=env
    assessment=assess(client).json()
    package=review(client,assessment).json()
    # Simulate owner/storage corruption in this disposable SQLite database.
    with engine.begin() as connection:
        connection.exec_driver_sql('DROP TRIGGER py12_evaluation_snapshots_update')
        connection.execute(update(PY12EvaluationSnapshotRecord).where(
            PY12EvaluationSnapshotRecord.assessment_id==UUID(assessment['assessment_id'])).values({field:value}))
    assert transition(client,package).status_code==503


def test_private_or_revoked_payment_evidence_blocks_read_replay_and_review(env):
    client,engine,state=env
    install_runtime(state)
    assessment=assess(client).json()
    package=review(client,assessment).json()
    with engine.begin() as connection:
        connection.execute(text("UPDATE document SET visibility='ORGANIZATION_PRIVATE' WHERE document_id=:id"),{'id':DOC_SHARED.hex})
    assert client.get('/assessments/'+assessment['assessment_id'],headers=_auth('assessor-1')).status_code==403
    assert assess(client).status_code==403
    assert transition(client,package).status_code==403


def test_trusted_payment_evidence_is_used_and_review_cannot_change_financials(env):
    client,_,state=env
    install_runtime(state)
    assessment=assess(client).json()
    assert assessment['assessment']['current_payment_total']=='200.00'
    package=review(client,assessment).json()
    assert transition(client,package).status_code==200
    stored=client.get('/assessments/'+assessment['assessment_id'],headers=_auth('assessor-1')).json()
    assert stored['assessment']==assessment['assessment']
    assert not any(stored[name] for name in ('is_legal_determination','is_settlement_authorization','is_payment_authorization','is_filing_authorization'))
