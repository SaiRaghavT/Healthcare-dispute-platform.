"""Stage 6 synthetic protected workflow; disposable migrated SQLite, never PostgreSQL."""
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import test_py12_scoped_integration as upstream
from test_py12_protected_api import (
    env, _auth, CLAIM_1, DISPUTE_1, DOC_SHARED, LINE_1, NOW, ORG_PAYER_1,
)
from test_py12_stage5b_remediation import assess, counts, install_runtime, transition
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import restore_snapshot
from app.modules.payer_preidr.agents.py12_financial_exposure.governance_service import PRODUCTION_FINANCIAL_REGISTRY
from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialAssessmentResponse, MoneyEntry
from app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.py12_persistence_models import (
    PY12AuditEvent, PY12EvaluationSnapshotRecord, PY12ReviewRevision, PY12UpstreamPin,
)
from app.modules.payer_preidr.py12_persistence_service import validated_evaluation_snapshot


@pytest.fixture
def integrated(env, monkeypatch):
    """Bind existing typed upstream fixtures to the protected API's canonical scope."""
    client, engine, state = env
    for key, value in dict(DISPUTE_ID=DISPUTE_1, CLAIM_ID=CLAIM_1, LINE_1=LINE_1,
                           PAYER_ORG=ORG_PAYER_1, CLAIM_NUM='CLM-5B-1',
                           NOW=NOW, CYCLE_ID=None).items():
        monkeypatch.setattr(upstream, key, value)
    real_batch = upstream.run_py11

    def one_line(payload, config=None):
        return real_batch({**payload, 'line_items': payload['line_items'][:1]}, config)

    monkeypatch.setattr(upstream, 'run_py11', one_line)
    p11 = upstream.make_py11()
    batch_scope = p11.assessment.scope.model_copy(update={'lines': p11.assessment.scope.lines[:1]})
    p11 = p11.model_copy(update={'assessment': p11.assessment.model_copy(update={'scope': batch_scope})})
    contexts = (upstream.make_py05(), upstream.make_py07(), upstream.make_py08(), p11)
    pins = tuple(upstream.make_pin(source, value) for source, value in
                 zip(('PY-05', 'PY-07', 'PY-08', 'PY-11'), contexts))
    install_runtime(state)
    base_provider = state['runtime']
    state['upstream_mode'] = 'valid'

    def provider(*args):
        runtime = base_provider(*args)
        selected = pins
        if state['upstream_mode'] == 'missing':
            selected = pins[1:]
        elif state['upstream_mode'] == 'stale':
            selected = (pins[0].model_copy(update={'valid_until': NOW - timedelta(seconds=1)}), *pins[1:])
        elif state['upstream_mode'] == 'conflict':
            selected = (pins[0].model_copy(update={'payload_digest': '0' * 64}), *pins[1:])
        payment = dict(currency='USD', source_reference=str(DOC_SHARED))
        financials = runtime.request.financials.model_copy(update={
            'additional_payments': [MoneyEntry(entry_id='verified-supplement', amount='20.00', **payment)],
            'adjustments': [MoneyEntry(entry_id='verified-recoupment', amount='20.00', kind='reversal', **payment)],
        })
        return runtime.model_copy(update={
            'request': runtime.request.model_copy(update={'financials': financials}),
            'context': runtime.context.model_copy(update={'pins': selected}),
            **{name: (value,) for name, value in zip(('py05', 'py07', 'py08', 'py11'), contexts)},
        })

    state['runtime'] = provider
    return client, engine, state


def complete(client, package, key='complete', scenario_ids=('idr-1',)):
    return client.post(f"/reviews/{package['review_id']}/transitions", json=dict(
        expected_revision=package['revision'], expected_package_digest=package['package_digest'],
        assessment_digest=package['assessment_digest'], action='COMPLETE', disposition='ACKNOWLEDGED',
        rationale='Independent synthetic evidence review; no payment or settlement authority.',
        evidence_references=[str(DOC_SHARED)], reviewed_scenario_ids=list(scenario_ids)),
        headers={**_auth('reviewer-1'), 'Idempotency-Key': key})


def test_protected_typed_workflow_through_review_and_actual_downstream_contracts(integrated):
    client, engine, _ = integrated
    created = assess(client, prepare_review=True)
    assert created.status_code == 201, created.text
    view = created.json()
    assert view['selection_status'] == 'SELECTED'
    assert view['assessment']['current_payment_total'] == '200.00'
    assert view['assessment']['scenarios'][0]['costs'] == '325.00'
    assert view['assessment']['scenarios'][0]['lifetime_exposure'] == '775.00'
    assert view['assessment']['human_review_required']
    assert assess(client, prepare_review=True).json() == view
    package = client.get('/reviews/' + view['review_id'], headers=_auth('reviewer-1')).json()
    started = transition(client, package)
    assert started.status_code == 200, started.text
    finished = complete(client, started.json(), scenario_ids=tuple(s['scenario_id'] for s in view['assessment']['scenarios']))
    assert finished.status_code == 200, finished.text
    assert finished.json()['state'] == 'COMPLETED'
    assert complete(client, started.json()).json() == finished.json()
    assert client.get('/assessments/' + view['assessment_id'], headers=_auth('assessor-1')).json() == view
    assessment = FinancialAssessmentResponse.model_validate(view['assessment'])
    results = (
        run_py13(dict(dispute_id=str(DISPUTE_1), claim_number='CLM-5B-1', py12_financial_context=assessment)),
        run_py15(dict(dispute_id=str(DISPUTE_1), claim_number='CLM-5B-1', py12_financial_context=assessment)),
        run_py16(dict(dispute_id=str(DISPUTE_1), py12_financial_result=assessment)),
    )
    assert all(result.dispute_id == str(DISPUTE_1) for result in results)
    assert all(not view[name] for name in (
        'is_payment_authorization', 'is_settlement_authorization', 'is_filing_authorization', 'is_legal_determination'))
    with Session(engine) as session:
        pins = session.scalars(select(PY12UpstreamPin)).all()
        assert {'PY-05', 'PY-07', 'PY-08', 'PY-11'} <= {pin.source_agent for pin in pins}
        snapshot = session.get(PY12EvaluationSnapshotRecord, UUID(view['assessment_id']))
        audit = validated_evaluation_snapshot(snapshot)
        original = restore_snapshot(audit.input_snapshot)
        assert original['financials']['initial_payment']['entry_id'] == 'verified-payment'
        assert original['financials']['adjustments'][0]['entry_id'] == 'verified-recoupment'
        assert 'CANONICAL-PAID' not in snapshot.audit_snapshot
        history = session.scalars(select(PY12ReviewRevision)).all()
        assert len(history) == 3
        events = session.scalars(select(PY12AuditEvent).where(PY12AuditEvent.assessment_id == UUID(view['assessment_id']))).all()
        assert len(events) == 4
    assert not PRODUCTION_FINANCIAL_REGISTRY.bundles


@pytest.mark.parametrize('mode', ['missing', 'stale', 'conflict'])
def test_unresolved_upstream_never_looks_financially_approved(integrated, mode):
    client, engine, state = integrated
    state['upstream_mode'] = mode
    before = counts(engine)
    response = assess(client, prepare_review=True)
    if mode == 'stale':
        assert response.status_code == 409, response.text
        assert counts(engine) == before
    else:
        assert response.status_code == 201, response.text
        view = response.json()
        assert view['assessment']['status'] in {'UNKNOWN', 'CONFLICT'}
        assert view['assessment']['human_review_required']
        assert not view['is_payment_authorization']


@pytest.mark.parametrize('operation', ['read', 'retry', 'complete'])
def test_payment_evidence_revocation_remains_enforced_across_whole_workflow(integrated, operation):
    client, engine, state = integrated
    created = assess(client, prepare_review=True)
    assert created.status_code == 201, created.text
    view = created.json()
    package = client.get('/reviews/' + view['review_id'], headers=_auth('reviewer-1')).json()
    started = transition(client, package)
    assert started.status_code == 200, started.text
    before = counts(engine)
    state['evidence'] = lambda session, actor, scope, refs, now: str(DOC_SHARED) not in refs
    if operation == 'read':
        response = client.get('/assessments/' + view['assessment_id'], headers=_auth('assessor-1'))
    elif operation == 'retry':
        response = assess(client, prepare_review=True)
    else:
        response = complete(client, started.json())
    assert response.status_code == 403, response.text
    assert counts(engine) == before


def test_human_acknowledgement_cannot_repair_missing_rules_or_payment_events(env):
    client, _, _ = env
    response = assess(client, prepare_review=True)
    assert response.status_code == 201, response.text
    view = response.json()
    assert view['selection_status'] == 'UNKNOWN'
    assert view['assessment']['current_payment_total'] is None
    assert view['summary']['claims'][0]['paid_amount'] == '200.00'
    package = client.get('/reviews/' + view['review_id'], headers=_auth('reviewer-1')).json()
    started = transition(client, package)
    assert started.status_code == 200, started.text
    finished = complete(client, started.json(), scenario_ids=tuple(s['scenario_id'] for s in view['assessment']['scenarios']))
    assert finished.status_code == 200, finished.text
    stored = client.get('/assessments/' + view['assessment_id'], headers=_auth('assessor-1')).json()
    assert stored == view
    assert stored['assessment']['status'] == 'UNKNOWN'
    assert stored['assessment']['human_review_required']
    assert not finished.json()['is_payment_authorization']


def test_standard_orchestrator_is_legacy_not_a_trusted_upstream_provider(monkeypatch):
    from test_payer_preidr_orchestrator import request
    from app.modules.payer_preidr.graph import orchestrator
    actual = orchestrator.run_py12
    observed = []

    def legacy(payload, config=None):
        observed.append(payload.model_dump(mode='json'))
        return actual(payload, config)

    monkeypatch.setattr(orchestrator, 'run_py12', legacy)
    result = orchestrator.run_payer_orchestrator(request())
    assert len(observed) == 1
    assert result.py12_result.current_payment_total is None
    assert result.py12_result.human_review_required
    assert result.human_review_required
    assert not result.is_submission_authorization
    assert 'pins' not in observed[0]


@pytest.mark.parametrize('initial,additional,adjustment,kind,expected', [
    ('200.00', '20.00', '20.00', 'reversal', True),
    ('180.00', None, '20.00', 'increase', True),
    ('200.00', None, '20.00', 'reversal', False),
])
def test_canonical_payment_reconciliation_uses_the_same_net_as_exposure(initial, additional, adjustment, kind, expected):
    from app.modules.payer_preidr.agents.py12_financial_exposure.canonical_adapter import prepare_canonical_financials
    from app.modules.payer_preidr.agents.py12_financial_exposure.schemas import FinancialAssessmentRequest
    money = dict(currency='USD', source_reference=str(upstream.DOC_SHARED))
    payload = upstream.base_request(financials=dict(
        currency='USD', initial_payment=dict(entry_id='initial', amount=initial, **money),
        additional_payments=[] if additional is None else [dict(entry_id='supplement', amount=additional, **money)],
        adjustments=[dict(entry_id='correction', amount=adjustment, kind=kind, **money)]))
    prepared, _, findings, _ = prepare_canonical_financials(
        FinancialAssessmentRequest.model_validate(payload), upstream.build_scope(), upstream.build_records())
    assert (prepared is not None) == expected
    assert any(f.code == 'caller_canonical_paid_mismatch' for f in findings) == (not expected)
