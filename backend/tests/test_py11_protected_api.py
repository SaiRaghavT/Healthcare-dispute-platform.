"""Synthetic operational integration on migrated disposable SQLite, never PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, date
from threading import Barrier
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select, func, update, delete
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr import py11_api as api
from app.modules.payer_preidr.py11_db import get_py11_db
from app.modules.payer_preidr.py11_security import require_py11_subject, member_key, ROLE_PERMISSIONS
from app.modules.payer_preidr.py11_persistence_models import (
    PY11Assessment, PY11ScopeMember, PY11AssessmentHead, PY11Review, PY11ReviewRevision,
    PY11AuditEvent, PY11Idempotency, PY11AccessGrant,
)
from app.modules.payer_preidr.py11_providers import BatchRuntime
from app.modules.payer_preidr.py07_canonical_models import CanonicalBase, CanonicalOrganization, CanonicalDispute, CanonicalClaim, CanonicalLine
from app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentRequest
from test_py11_scoped_integration import scenario, NOW, D, C, L1, L2, NUMBER
from test_py11_rule_governance import environment

ACTOR = 'synthetic-py11-operator'
PREFIX = '/api/v1/py11'
MODELS = (PY11Assessment, PY11ScopeMember, PY11AssessmentHead, PY11Review, PY11ReviewRevision, PY11AuditEvent, PY11Idempotency)


def counts(engine):
    with Session(engine) as session:
        return tuple(session.scalar(select(func.count()).select_from(model)) for model in MODELS)


@pytest.fixture
def batching_api(tmp_path, scenario):
    engine = create_engine('sqlite:///' + (tmp_path/'py11.sqlite').as_posix(), connect_args={'check_same_thread': False, 'timeout': 10},
        execution_options={'schema_translate_map': {'public': None, 'pre_idr_payer': None}})
    @event.listens_for(engine, 'connect')
    def fks(connection, _):
        connection.execute('PRAGMA foreign_keys=ON')
    with engine.begin() as connection:
        CanonicalBase.metadata.create_all(connection)
        cfg = Config('backend/alembic_py11.ini')
        cfg.attributes['connection'] = connection
        command.upgrade(cfg, 'head')
    org = uuid4()
    with Session(engine) as session:
        session.add(CanonicalOrganization(organization_id=org, organization_name='Synthetic payer', organization_type='PAYER', is_active=True))
        session.flush()
        session.add(CanonicalDispute(dispute_id=D, organization_id=org, organization_type='PAYER', workflow_side='PAYER'))
        session.flush()
        session.add(CanonicalClaim(dispute_claim_id=C, dispute_id=D, claim_number=NUMBER))
        session.flush()
        for line in (L1, L2):
            session.add(CanonicalLine(line_item_id=line, dispute_claim_id=C, dispute_id=D, line_number=1,
                service_date=date(2026,11,9), service_code='CPT-A', service_code_system='synthetic-code-system'))
        session.flush()
        for member in scenario['context'].scope.lines:
            for permission in ROLE_PERMISSIONS['SUPERVISOR']:
                session.add(PY11AccessGrant(subject_reference=ACTOR, dispute_id=D, member_key=member_key(member),
                    permission=permission, claim_id=member.claim_id, line_id=member.line_id, cycle_id=member.negotiation_cycle_id,
                    role='SUPERVISOR', policy_reference='synthetic-policy', valid_until=NOW+timedelta(days=1), active=True))
        session.commit()
    _, registry, governance = environment(scenario)
    state = {'evidence': True, 'runtime': True, 'calls': 0, 'changed': False}

    def runtime(session, subject, scope, identifier, evaluation_at, checked_at):
        assert not session.new and not session.dirty
        state['calls'] += 1
        request = BatchAssessmentRequest.model_validate(scenario['payload']).model_copy(update={
            'assessment_id': identifier, 'assessment_timestamp': evaluation_at})
        selected = governance
        if state['changed'] and state['calls'] % 2 == 0:
            selected = governance.model_copy(update={'released_bundle_digests': frozenset()})
        return BatchRuntime(request=request, context=scenario['context'].model_copy(update={'scope':scope,'evaluation_at':evaluation_at}),
            governance=selected.model_copy(update={'evaluation_at':evaluation_at}), registry=registry,
            py07=scenario['py07'], py08=scenario['py08'])

    def db():
        with Session(engine, autoflush=False) as session:
            yield session

    def visibility(*args):
        return state['evidence']

    api.py11_app.dependency_overrides.update({get_py11_db: db, require_py11_subject: lambda: ACTOR,
        api.get_py11_clock: lambda: lambda: NOW, api.get_py11_runtime_provider: lambda: runtime,
        api.get_py11_evidence_provider: lambda: visibility})
    app = FastAPI()
    app.mount(PREFIX, api.py11_app)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, engine, state, scenario
    api.py11_app.dependency_overrides.clear()
    engine.dispose()


def assess(client, scenario, key='assessment-1', **changes):
    body = dict(lines=scenario['context'].scope.model_dump(mode='json')['lines'], correlation_id='synthetic-api')
    body.update(changes)
    return client.post(f'{PREFIX}/disputes/{D}/assessments', json=body, headers={'Idempotency-Key': key})


def create(client, assessment, key='review-1'):
    return client.post(f"{PREFIX}/assessments/{assessment['assessment_id']}/reviews", headers={'Idempotency-Key': key})


def transition(client, review, action='START', key='transition-1', **changes):
    body = dict(expected_revision=review['revision'], expected_package_digest=review['package_digest'],
        assessment_digest=review['assessment_digest'], action=action, rationale='Synthetic human observation',
        evidence_references=['synthetic-review-evidence'])
    body.update(changes)
    return client.post(f"{PREFIX}/reviews/{review['review_id']}/transitions", json=body, headers={'Idempotency-Key': key})


def test_governed_assessment_retains_members_lineage_and_history(batching_api):
    client, engine, state, scenario = batching_api
    response = assess(client, scenario)
    assert response.status_code == 201, response.text
    view = response.json()
    assert view['assessment']['proposed_groups'] and view['assessment']['is_submission_authorization'] is False
    assert view['assessment']['correlation_id'] == 'synthetic-api'
    assert counts(engine) == (1, 2, 1, 0, 0, 1, 1)
    assert client.get(f"{PREFIX}/assessments/{view['assessment_id']}").json() == view
    result = client.get(f'{PREFIX}/disputes/{D}/assessments')
    assert result.status_code == 200, result.text
    assert result.json() == [view]
    with Session(engine) as session:
        snapshot = session.get(PY11Assessment, UUID(view['assessment_id'])).governance_snapshot
        assert 'synthetic-batching' in snapshot and 'synthetic-py07' in snapshot
    assert state['calls'] == 2


def test_review_lifecycle_keeps_automated_result_unchanged(batching_api):
    client, engine, _, scenario = batching_api
    assessment = assess(client, scenario).json()
    original = assessment['assessment']
    response = create(client, assessment)
    assert response.status_code == 201, response.text
    review = response.json()
    for index, (action, target) in enumerate([('START','IN_REVIEW'),('OBSERVE','IN_REVIEW'),
        ('REQUEST_INFORMATION','NEEDS_MORE_INFORMATION'),('START','IN_REVIEW'),('COMPLETE','COMPLETED')]):
        response = transition(client, review, action, f'action-{index}')
        assert response.status_code == 200, response.text
        review = response.json()
        assert review['state'] == target
        assert review['is_submission_authorization'] is False
    assert len(review['history']) == 5
    assert client.get(f"{PREFIX}/reviews/{review['review_id']}").json() == review
    assert client.get(f"{PREFIX}/assessments/{assessment['assessment_id']}").json()['assessment'] == original
    assert counts(engine) == (1,2,1,1,6,7,7)


@pytest.mark.parametrize('permission', ['assessment.execute', 'assessment.read', 'review.create', 'review.read', 'review.start'])
def test_every_member_requires_independent_capability(batching_api, permission):
    client, engine, _, scenario = batching_api
    assessment = assess(client, scenario).json()
    review = create(client, assessment).json()
    with Session(engine) as session:
        session.execute(update(PY11AccessGrant).where(PY11AccessGrant.line_id == L2,
            PY11AccessGrant.permission == permission).values(active=False))
        session.commit()
    if permission == 'assessment.execute': response = assess(client, scenario, 'denied')
    elif permission == 'assessment.read': response = client.get(f"{PREFIX}/assessments/{assessment['assessment_id']}")
    elif permission == 'review.create': response = create(client, assessment, 'denied')
    elif permission == 'review.read': response = client.get(f"{PREFIX}/reviews/{review['review_id']}")
    else: response = transition(client, review)
    assert response.status_code in {403,404}, response.text


@pytest.mark.parametrize('field,value', [('claim_id',str(uuid4())),('line_id',str(uuid4())),('negotiation_cycle_id','other-cycle')])
def test_spoofed_member_scope_is_denied(batching_api, field, value):
    client, _, _, scenario = batching_api
    lines = scenario['context'].scope.model_dump(mode='json')['lines']
    lines[0][field] = value
    response = assess(client, scenario, lines=lines)
    assert response.status_code == 403


def test_cross_dispute_url_denied_without_provider_reads(batching_api):
    client, _, state, scenario = batching_api
    response = client.post(f'{PREFIX}/disputes/{uuid4()}/assessments',
        json={'lines':scenario['context'].scope.model_dump(mode='json')['lines'],'correlation_id':'synthetic'},
        headers={'Idempotency-Key':'cross-dispute'})
    assert response.status_code == 403
    assert state['calls'] == 0


def test_assessment_idempotency_and_head_cas(batching_api):
    client, engine, _, scenario = batching_api
    first = assess(client, scenario)
    assert first.status_code == 201, first.text
    assert assess(client, scenario).json() == first.json()
    assert assess(client, scenario, correlation_id='different').status_code == 409
    assert assess(client, scenario, 'new-key').status_code == 409
    result = assess(client, scenario, 'new-head', expected_head_revision=1, expected_head_digest=first.json()['digest'])
    assert result.status_code == 201, result.text
    assert result.json()['revision'] == 2
    assert counts(engine)[:3] == (2,4,1)
    assert create(client, first.json()).status_code == 409


def test_review_idempotency_cas_and_terminal_state(batching_api):
    client, engine, _, scenario = batching_api
    assessment = assess(client, scenario).json()
    review = create(client, assessment).json()
    assert create(client, assessment).json() == review
    assert create(client, assessment, 'other-key').status_code == 409
    first = transition(client, review)
    assert first.status_code == 200, first.text
    assert transition(client, review).json() == first.json()
    assert transition(client, review, key='stale').status_code == 409
    cancelled = transition(client, first.json(), 'CANCEL', 'cancel')
    assert cancelled.status_code == 200
    assert transition(client, cancelled.json(), key='terminal').status_code == 409


@pytest.mark.parametrize('operation', ['read','replay','review_read','transition'])
def test_revoked_evidence_blocks_reads_and_retries(batching_api, operation):
    client, engine, state, scenario = batching_api
    assessment = assess(client, scenario).json()
    review = create(client, assessment).json()
    state['evidence'] = False
    before = counts(engine)
    if operation == 'read': response = client.get(f"{PREFIX}/assessments/{assessment['assessment_id']}")
    elif operation == 'replay': response = assess(client, scenario)
    elif operation == 'review_read': response = client.get(f"{PREFIX}/reviews/{review['review_id']}")
    else: response = transition(client, review)
    assert response.status_code == 403, response.text
    assert counts(engine) == before


def test_current_trust_change_rolls_back_all_assessment_rows(batching_api):
    client, engine, state, scenario = batching_api
    state['changed'] = True
    response = assess(client, scenario)
    assert response.status_code == 409, response.text
    assert counts(engine) == (0,0,0,0,0,0,0)


def test_empty_production_rules_never_use_legacy_fallback(batching_api):
    client, engine, _, scenario = batching_api
    api.py11_app.dependency_overrides[api.get_py11_runtime_provider] = lambda: None
    response = assess(client, scenario)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result['assessment']['overall_status'] == 'UNKNOWN'
    assert not result['assessment']['proposed_groups']
    review = create(client, result).json()
    review = transition(client, review).json()
    complete = transition(client, review, 'COMPLETE', 'complete')
    assert complete.status_code == 200, complete.text
    assert client.get(f"{PREFIX}/assessments/{result['assessment_id']}").json()['assessment']['overall_status'] == 'UNKNOWN'


@pytest.mark.parametrize('field,value', [('action','APPROVE_RULE'),('rationale',' '),('evidence_references',[]),
    ('reviewer_id','forged'),('is_submission_authorization',True)])
def test_untrusted_or_invalid_review_fields_rejected(batching_api, field, value):
    client, _, _, scenario = batching_api
    review = create(client, assess(client, scenario).json()).json()
    assert transition(client, review, **{field:value}).status_code == 422


def test_disposition_requires_exact_assessment_group_binding(batching_api):
    client, _, _, scenario = batching_api
    assessment = assess(client, scenario).json()
    review = transition(client, create(client, assessment).json()).json()
    assert transition(client, review, 'COMPLETE', 'bad-group', group_dispositions=[{
        'group_id':'unrelated-group','disposition':'PROPOSAL_ACCEPTED'}]).status_code == 422
    good = transition(client, review, 'COMPLETE', 'good-group', group_dispositions=[{
        'group_id':assessment['assessment']['proposed_groups'][0]['group_id'],'disposition':'PROPOSAL_ACCEPTED'}])
    assert good.status_code == 200, good.text
    event = good.json()['history'][-1]
    assert event['assessment_id'] == assessment['assessment_id'] and event['assessment_digest'] == assessment['digest']


@pytest.mark.parametrize('model', [PY11Assessment,PY11ScopeMember,PY11ReviewRevision,PY11AuditEvent,PY11Idempotency])
@pytest.mark.parametrize('operation', ['update','delete'])
def test_immutable_tables_reject_actual_sql_mutations(batching_api, model, operation):
    client, engine, _, scenario = batching_api
    create(client, assess(client, scenario).json())
    before = counts(engine)
    with Session(engine) as session:
        statement = delete(model) if operation == 'delete' else update(model).values({list(model.__table__.primary_key)[0].name: list(model.__table__.primary_key)[0]})
        with pytest.raises(DBAPIError, match='immutable'):
            session.execute(statement)
        session.rollback()
    assert counts(engine) == before


def test_concurrent_assessment_requests_have_one_head_and_one_winner(batching_api):
    client, engine, _, scenario = batching_api
    barrier = Barrier(2)
    def worker(index):
        barrier.wait(timeout=10)
        return assess(client, scenario, f'concurrent-{index}').status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))
    assert sorted(results) == [201,409]
    assert counts(engine)[:3] == (1,2,1)


def test_concurrent_review_requests_have_one_revision_winner(batching_api):
    client, engine, _, scenario = batching_api
    review = create(client, assess(client, scenario).json()).json()
    barrier = Barrier(2)
    def worker(index):
        barrier.wait(timeout=10)
        return transition(client, review, key=f'concurrent-review-{index}').status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))
    assert sorted(results) == [200,409]
    assert counts(engine)[4] == 2


def test_commit_failure_rolls_back_assessment_and_all_related_rows(batching_api, monkeypatch):
    client, engine, _, scenario = batching_api
    def fail(_):
        raise RuntimeError('synthetic commit failure')
    monkeypatch.setattr(Session, 'commit', fail)
    assert assess(client, scenario).status_code == 500
    assert counts(engine) == (0,0,0,0,0,0,0)


@pytest.mark.parametrize('method,path', [('post',f'/disputes/{D}/assessments'),('get',f'/disputes/{D}/assessments'),
    ('get',f'/assessments/{D}'),('post',f'/assessments/{D}/reviews'),('get',f'/reviews/{D}'),('post',f'/reviews/{D}/transitions')])
def test_all_six_routes_require_trusted_authentication(batching_api, method, path):
    client, _, _, scenario = batching_api
    api.py11_app.dependency_overrides.pop(require_py11_subject)
    response = getattr(client, method)(PREFIX+path)
    assert response.status_code == 401, response.text


@pytest.mark.parametrize('field,value', [('rules',[]),('governance',{}),('actor_reference','forged'),
    ('py07',[]),('registry',{}),('allow_test_fixtures',True)])
def test_request_cannot_supply_authority(batching_api, field, value):
    client, engine, state, scenario = batching_api
    assert assess(client, scenario, **{field:value}).status_code == 422
    assert counts(engine) == (0,0,0,0,0,0,0) and state['calls'] == 0


@pytest.mark.parametrize('provider', ['runtime','evidence','grant'])
def test_provider_failure_is_sanitized_and_leaves_no_rows(batching_api, provider):
    client, engine, _, scenario = batching_api
    def failed(*args):
        raise RuntimeError('synthetic-private-provider-detail')
    target = {'runtime':api.get_py11_runtime_provider, 'evidence':api.get_py11_evidence_provider,
              'grant':api.get_py11_grant_provider}[provider]
    api.py11_app.dependency_overrides[target] = lambda: failed
    response = assess(client, scenario)
    assert response.status_code == 503, response.text
    assert 'synthetic-private-provider-detail' not in response.text
    assert counts(engine) == (0,0,0,0,0,0,0)


def test_optional_grant_provider_cannot_bypass_local_grants(batching_api):
    client, engine, _, scenario = batching_api
    api.py11_app.dependency_overrides[api.get_py11_grant_provider] = lambda: lambda *args: True
    with Session(engine) as session:
        session.execute(delete(PY11AccessGrant))
        session.commit()
    assert assess(client, scenario).status_code == 403


def test_grant_revocation_between_evaluation_and_commit_rolls_back(batching_api):
    client, engine, _, scenario = batching_api
    calls = []
    def changed(session, actor, scope, permission, now):
        calls.append(permission)
        return len(calls) == 1
    api.py11_app.dependency_overrides[api.get_py11_grant_provider] = lambda: changed
    response = assess(client, scenario)
    assert response.status_code == 403
    assert calls == ['assessment.execute','assessment.execute']
    assert counts(engine) == (0,0,0,0,0,0,0)


def test_evidence_revocation_between_evaluation_and_commit_rolls_back(batching_api):
    client, engine, _, scenario = batching_api
    calls = []
    def changed(*args):
        calls.append(1)
        return len(calls) == 1
    api.py11_app.dependency_overrides[api.get_py11_evidence_provider] = lambda: changed
    assert assess(client, scenario).status_code == 403
    assert counts(engine) == (0,0,0,0,0,0,0)


@pytest.mark.parametrize('kind', ['scope','assessment','timestamp','type'])
def test_trusted_runtime_still_requires_exact_identity_binding(batching_api, kind):
    client, engine, _, scenario = batching_api
    original = api.py11_app.dependency_overrides[api.get_py11_runtime_provider]()
    def altered(*args):
        runtime = original(*args)
        if kind == 'type': return runtime.model_dump(mode='python')
        if kind == 'scope': return runtime.model_copy(update={'context':runtime.context.model_copy(update={
            'scope':runtime.context.scope.model_copy(update={'dispute_id':uuid4()})})})
        request = runtime.request.model_copy(update={'assessment_id':uuid4()} if kind == 'assessment' else {'assessment_timestamp':NOW-timedelta(days=1)})
        return runtime.model_copy(update={'request':request})
    api.py11_app.dependency_overrides[api.get_py11_runtime_provider] = lambda: altered
    assert assess(client, scenario).status_code == 503
    assert counts(engine) == (0,0,0,0,0,0,0)


def test_provider_pending_writes_are_rejected_and_rolled_back(batching_api):
    client, engine, _, scenario = batching_api
    original = api.py11_app.dependency_overrides[api.get_py11_runtime_provider]()
    def dirty(session, *args):
        runtime = original(session, *args)
        session.add(CanonicalClaim(dispute_claim_id=uuid4(), dispute_id=D, claim_number='synthetic-forbidden-write'))
        return runtime
    api.py11_app.dependency_overrides[api.get_py11_runtime_provider] = lambda: dirty
    assert assess(client, scenario).status_code == 503
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CanonicalClaim)) == 1
    assert counts(engine) == (0,0,0,0,0,0,0)


def test_stale_upstream_during_review_blocks_new_disposition(batching_api):
    client, engine, _, scenario = batching_api
    review = create(client, assess(client, scenario).json()).json()
    before = counts(engine)
    api.py11_app.dependency_overrides[api.get_py11_clock] = lambda: lambda: NOW+timedelta(hours=2)
    response = transition(client, review)
    assert response.status_code == 409, response.text
    assert counts(engine) == before


def test_released_rule_change_requires_reassessment_before_review(batching_api):
    client, engine, _, scenario = batching_api
    review = create(client, assess(client, scenario).json()).json()
    original = api.py11_app.dependency_overrides[api.get_py11_runtime_provider]()
    def changed(*args):
        result = original(*args)
        return result.model_copy(update={'governance':result.governance.model_copy(update={'released_bundle_digests':frozenset()})})
    api.py11_app.dependency_overrides[api.get_py11_runtime_provider] = lambda: changed
    assert transition(client, review).status_code == 409
    assert counts(engine)[4] == 1


def test_database_rejects_line_bound_to_wrong_claim(batching_api):
    _, engine, _, scenario = batching_api
    other = uuid4()
    with Session(engine) as session:
        session.add(CanonicalClaim(dispute_claim_id=other, dispute_id=D, claim_number='synthetic-other-claim'))
        session.commit()
        with pytest.raises(DBAPIError, match='ownership mismatch'):
            session.execute(update(PY11AccessGrant).where(PY11AccessGrant.line_id == L1).values(claim_id=other))
        session.rollback()


def test_history_does_not_expose_partially_authorized_assessment(batching_api):
    client, engine, _, scenario = batching_api
    assess(client, scenario)
    with Session(engine) as session:
        session.execute(update(PY11AccessGrant).where(PY11AccessGrant.line_id == L2,
            PY11AccessGrant.permission == 'assessment.read').values(active=False))
        session.commit()
    response = client.get(f'{PREFIX}/disputes/{D}/assessments')
    assert response.status_code == 200 and response.json() == []


def test_review_head_rollback_is_detected_from_immutable_revisions(batching_api):
    client, engine, _, scenario = batching_api
    first = create(client, assess(client, scenario).json()).json()
    assert transition(client, first).status_code == 200
    with Session(engine) as session:
        session.execute(update(PY11Review).where(PY11Review.id == UUID(first['review_id'])).values(
            revision=0, state='PENDING', package_digest=first['package_digest']))
        session.commit()
    assert client.get(f"{PREFIX}/reviews/{first['review_id']}").status_code == 503


def test_review_commit_failure_preserves_previous_revision(batching_api, monkeypatch):
    client, engine, _, scenario = batching_api
    review = create(client, assess(client, scenario).json()).json()
    before = counts(engine)
    def fail(_):
        raise RuntimeError('synthetic failed review commit')
    monkeypatch.setattr(Session, 'commit', fail)
    assert transition(client, review).status_code == 500
    assert counts(engine) == before


def test_concurrent_idempotent_requests_replay_one_assessment(batching_api):
    client, engine, _, scenario = batching_api
    barrier = Barrier(2)
    def worker(_):
        barrier.wait(timeout=10)
        response = assess(client, scenario, 'same-key')
        assert response.status_code == 201, response.text
        return response.json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))
    assert results[0] == results[1]
    assert counts(engine)[:3] == (1,2,1)
