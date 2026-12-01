"""Synthetic scoped triage over existing isolated SQLite fixtures; no live DB."""
from datetime import timedelta
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from test_py12_protected_api import env, DISPUTE_1, CLAIM_1, LINE_1, ORG_PAYER_1, DOC_SHARED, DOC_PRIVATE, NOW
from test_py12_end_to_end import integrated
from test_py12_stage5b_remediation import assess
from test_py13_dispute_triage import policy
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest, restore_snapshot
from app.modules.payer_preidr.agents.py13_dispute_triage import run_scoped_py13
from app.modules.payer_preidr.agents.py13_dispute_triage.canonical_adapter import read_canonical_records
from app.modules.payer_preidr.agents.py13_dispute_triage.integration_schemas import (
    CanonicalTriageScope, TrustedTriageContext, UpstreamTriagePin, PY12TriageContext, ScopedTriageResult,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.upstream_adapter import describe, evidence_references
from app.modules.payer_preidr.py11_security import scope_key as batch_scope_key
from app.modules.payer_preidr.py12_api_schemas import FinancialAssessmentView
from app.modules.payer_preidr.py12_persistence_models import PY12EvaluationSnapshotRecord, PY12AccessGrant
from app.modules.payer_preidr.py12_security import member_key


@pytest.fixture
def example(integrated, monkeypatch):
    client, engine, state = integrated
    import test_py12_scoped_integration as source_fixtures
    original_environment = source_fixtures.environment

    def fresh_environment(*args, **kwargs):
        request, bundle, calendar, context = original_environment(*args, **kwargs)
        return request, bundle, calendar, replace(context, evaluation_at=NOW)

    monkeypatch.setattr(source_fixtures, 'environment', fresh_environment)
    cycle = 'synthetic-triage-cycle'
    monkeypatch.setattr(source_fixtures, 'CYCLE_ID', cycle)
    fresh_deadline = source_fixtures.make_py08()
    # Isolated fixture grants explicitly cover this synthetic cycle.
    with Session(engine) as session:
        for grant in session.scalars(select(PY12AccessGrant)):
            grant.cycle_id = cycle
            grant.member_key = member_key(grant.claim_id, grant.line_id, cycle)
        session.commit()
    base = state['runtime']
    runtimes = []

    def real_snapshots(*args):
        runtime = base(*args)
        envelope = runtime.py11[0]
        batch_scope = envelope.assessment.scope.model_copy(update={'lines': tuple(
            line.model_copy(update={'negotiation_cycle_id': cycle}) for line in envelope.assessment.scope.lines)})
        view = envelope.assessment.model_copy(update={'scope': batch_scope, 'scope_key': batch_scope_key(batch_scope)})
        view = view.model_copy(update={'digest': snapshot_digest(view.model_dump(mode='python', exclude={'digest'}))})
        envelope = envelope.model_copy(update={'assessment': view})
        pins = tuple(pin.model_copy(update={'payload_digest': snapshot_digest(envelope)}) if pin.source == 'PY-11'
                     else source_fixtures.make_pin('PY-08', fresh_deadline) if pin.source == 'PY-08'
                     else pin for pin in runtime.context.pins)
        runtime = runtime.model_copy(update={'py11': (envelope,), 'py08': (fresh_deadline,),
            'context': runtime.context.model_copy(update={'pins': pins})})
        runtimes.append(runtime)
        return runtime

    state['runtime'] = real_snapshots
    response = assess(client, negotiation_cycle_id=cycle)
    assert response.status_code == 201, response.text
    financial = FinancialAssessmentView.model_validate(response.json())
    runtime = runtimes[-1]
    with Session(engine) as session:
        audit = session.get(PY12EvaluationSnapshotRecord, financial.assessment_id)
        raw_audit = restore_snapshot(audit.audit_snapshot)
    p12 = PY12TriageContext(contract_version='py12-assessment-v1', source_reference='py12://synthetic-assessment',
        assessment=financial, evaluation_snapshot=raw_audit)
    scope = CanonicalTriageScope(dispute_id=DISPUTE_1, caller_organization_id=ORG_PAYER_1,
        claims=financial.scope.claims, negotiation_cycle_id=financial.scope.negotiation_cycle_id)
    with Session(engine) as session:
        records = read_canonical_records(session, scope)
    values = {'PY-05': runtime.py05[0], 'PY-07': runtime.py07[0], 'PY-08': runtime.py08[0],
              'PY-11': runtime.py11[0], 'PY-12': p12}
    pins = []
    authorities = {}
    for source, value in values.items():
        info = describe(source, value)
        pin = UpstreamTriagePin(source=source, provider_reference='synthetic-provider:' + source,
            contract_version=value.contract_version, assessment_id=info['assessment_id'], scope_digest=snapshot_digest(scope),
            payload_digest=snapshot_digest(value), snapshot_digest=info['retained_digest'], versions=info['versions'],
            valid_until=NOW + timedelta(hours=1), verified_evidence_references=evidence_references(value))
        pins.append(pin)
        authorities[source] = (pin.provider_reference, pin.assessment_id, pin.payload_digest, pin.snapshot_digest)
    digest = snapshot_digest(records)
    authorities['canonical'] = ('synthetic-canonical', str(DISPUTE_1), digest, digest)
    context = TrustedTriageContext(scope=scope, subject_reference='synthetic-authorized-analyst',
        canonical_provider_reference='synthetic-canonical', evaluation_at=NOW, pins=tuple(pins))
    access = {'revoked': set(), 'provider_denied': set()}

    def provider(subject, source, reference, actual_scope, identifier, payload_digest, retained_digest, now):
        return (subject == context.subject_reference and actual_scope == scope and now == NOW
            and source not in access['provider_denied']
            and authorities[source] == (reference, identifier, payload_digest, retained_digest))

    def evidence(subject, actual_scope, refs, now):
        return not (access['revoked'] & refs)

    payload = dict(dispute_id=str(DISPUTE_1), claim_id=str(CLAIM_1), claim_number='CLM-5B-1',
        assessment_id=str(uuid4()), correlation_id='synthetic-py13-stage3', assessment_timestamp=NOW,
        evidence={'required_count': 1, 'available_count': 1, 'verification_status': 'verified'},
        operational={'workflow_status': 'synthetic-review'})
    return dict(engine=engine, records=records, context=context, values=values, access=access, authorities=authorities, runtime=runtime,
                provider=provider, evidence=evidence, payload=payload)


def execute(example, **changes):
    args = dict(context=example['context'], records=example['records'], config=policy(),
                provider_verifier=example['provider'], evidence_verifier=example['evidence'])
    args.update({source.lower().replace('-', ''): value for source, value in example['values'].items()})
    args.update(changes)
    return run_scoped_py13(example['payload'], **args)


def attest_changed_source(example, source, value):
    """The independent synthetic provider records a genuinely changed source version."""
    example['values'][source] = value
    info = describe(source, value)
    pins = []
    for pin in example['context'].pins:
        if pin.source == source:
            pin = pin.model_copy(update={'assessment_id': info['assessment_id'], 'payload_digest': snapshot_digest(value),
                'snapshot_digest': info['retained_digest'], 'versions': info['versions'],
                'verified_evidence_references': evidence_references(value)})
            example['authorities'][source] = (pin.provider_reference, pin.assessment_id, pin.payload_digest, pin.snapshot_digest)
        pins.append(pin)
    example['context'] = example['context'].model_copy(update={'pins': tuple(pins)})


def test_valid_authoritative_execution_and_unchanged_downstream_contracts(example):
    result = execute(example)
    assert result.status == 'READY', [(f.source, f.code) for f in result.findings]
    assert result.assessment.priority_status == 'CONFIGURED'
    assert len(result.assessment.dimensions) == 9
    assert result.assessment.human_review_required
    assert any(f.code == 'batch_groups_are_proposals_only' for f in result.findings)
    assert not result.assessment.is_financial_decision and not result.assessment.is_settlement_authorization
    from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
    from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
    assert run_py15(dict(dispute_id=str(DISPUTE_1), claim_number='CLM-5B-1', py13_triage_context=result.assessment)).dispute_id == str(DISPUTE_1)
    assert run_py16(dict(dispute_id=str(DISPUTE_1), py13_triage_result=result.assessment)).dispute_id == str(DISPUTE_1)
    assert execute(example).model_dump() == result.model_dump()


@pytest.mark.parametrize('source', ['PY-05', 'PY-07', 'PY-08', 'PY-11', 'PY-12'])
def test_missing_assessment_or_pin_fails_closed(example, source):
    context = example['context'].model_copy(update={'pins': tuple(p for p in example['context'].pins if p.source != source)})
    result = execute(example, context=context)
    assert result.status == 'UNKNOWN' and result.assessment.priority is None
    missing = execute(example, **{source.lower().replace('-', ''): None})
    assert missing.status == 'UNKNOWN' and missing.assessment.human_review_required


@pytest.mark.parametrize('field', ['valid_until', 'versions', 'payload_digest', 'snapshot_digest', 'provider_reference'])
def test_stale_or_tampered_pins_cannot_authorize_execution(example, field):
    context = example['context']
    pin = context.pins[-1]
    bad = {'valid_until': NOW, 'versions': {'ruleset': 'obsolete'}, 'payload_digest': '0' * 64,
           'snapshot_digest': '1' * 64, 'provider_reference': 'caller-approved-label'}[field]
    context = context.model_copy(update={'pins': (*context.pins[:-1], pin.model_copy(update={field: bad}))})
    result = execute(example, context=context)
    assert result.status in {'UNKNOWN', 'CONFLICT'} and result.assessment.priority is None


@pytest.mark.parametrize('kind', ['payer', 'dispute', 'claim', 'line', 'duplicate', 'missing'])
def test_canonical_composite_ownership_and_completeness(example, kind):
    records = example['records']
    if kind == 'payer':
        records = records.model_copy(update={'disputes': (records.disputes[0].model_copy(update={'organization_id': uuid4()}),)})
    elif kind == 'dispute':
        records = records.model_copy(update={'claims': (records.claims[0].model_copy(update={'dispute_id': uuid4()}),)})
    elif kind in {'claim', 'line'}:
        field = 'dispute_claim_id' if kind == 'claim' else 'dispute_id'
        records = records.model_copy(update={'lines': (records.lines[0].model_copy(update={field: uuid4()}),)})
    elif kind == 'duplicate':
        records = records.model_copy(update={'claims': records.claims * 2})
    else:
        records = records.model_copy(update={'lines': ()})
    result = execute(example, records=records)
    assert result.status in {'UNKNOWN', 'CONFLICT'} and result.assessment.priority is None
    assert 'records' not in restore_snapshot(result.canonical_snapshot)


@pytest.mark.parametrize('source', ['canonical', 'PY-05', 'PY-07', 'PY-08', 'PY-11', 'PY-12'])
def test_provider_authorization_is_independent_of_supplied_labels(example, source):
    example['access']['provider_denied'].add(source)
    result = execute(example)
    assert result.status == 'UNKNOWN' and result.assessment.priority is None


@pytest.mark.parametrize('mode', ['revoked', 'private', 'absent', 'verifier_missing'])
def test_evidence_visibility_revocation_is_fail_closed(example, mode):
    changes = {}
    if mode == 'revoked':
        example['access']['revoked'].add(str(DOC_SHARED))
    elif mode in {'private', 'absent'}:
        documents = tuple(doc.model_copy(update={'visibility': 'ORGANIZATION_PRIVATE', 'organization_id': uuid4()})
            if doc.document_id == DOC_SHARED else doc for doc in example['records'].documents)
        if mode == 'absent':
            documents = tuple(doc for doc in documents if doc.document_id != DOC_SHARED)
        # Independently re-attest only the canonical snapshot; evidence ACL still rejects the document.
        rows = example['records'].model_copy(update={'documents': documents})
        original = example['provider']
        changes.update(records=rows, provider_verifier=lambda subject, source, *args:
            True if source == 'canonical' else original(subject, source, *args))
    else:
        changes['evidence_verifier'] = None
    result = execute(example, **changes)
    assert result.status == 'UNKNOWN' and result.assessment.priority is None


def test_canonical_session_performs_selects_only_and_rejects_pending_writes(example):
    commands = []
    engine = example['engine']

    def record(conn, cursor, statement, *args):
        commands.append(statement.strip().split()[0].upper())

    event.listen(engine, 'before_cursor_execute', record)
    try:
        with Session(engine) as session:
            result = execute(example, records=None, session=session)
            assert result.status == 'READY', [(f.source, f.code) for f in result.findings]
            assert set(commands) == {'SELECT'}
            assert not session.new and not session.dirty and not session.deleted
    finally:
        event.remove(engine, 'before_cursor_execute', record)


def test_scoped_snapshots_are_immutable_and_tamper_evident(example):
    result = execute(example)
    with pytest.raises(Exception):
        result.canonical_snapshot = 'forged'
    data = result.model_dump()
    data['assessment_digest'] = '0' * 64
    with pytest.raises(ValueError):
        ScopedTriageResult.model_validate(data)
    assert result.assessment is not result.assessment
    assert str(DOC_PRIVATE) not in result.canonical_snapshot


def test_no_automatic_rule_activation_or_unverified_legacy_slots(example):
    result = execute(example, config=None)
    assert result.status == 'READY' and result.assessment.priority_status == 'UNCONFIGURED'
    example['payload']['py12_financial_context'] = example['values']['PY-12'].assessment.assessment.model_copy(
        update={'baseline_exposure': '999999'})
    result = execute(example)
    assert result.status == 'CONFLICT' and result.assessment.priority is None


@pytest.mark.parametrize('source', ['PY-05', 'PY-08'])
def test_authoritative_conflicts_remain_conflicts(example, source):
    value = example['values'][source]
    if source == 'PY-05':
        value = value.model_copy(update={'output': value.output.model_copy(update={'status': 'conflict', 'validated_qpa': None})})
    else:
        from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import AssessmentStatus
        view = value.assessment.model_copy(update={'assessment': value.assessment.assessment.model_copy(
            update={'overall_assessment_status': AssessmentStatus.CONFLICT})})
        view = view.model_copy(update={'digest': snapshot_digest(view.model_dump(mode='python', exclude={'digest'}))})
        value = value.model_copy(update={'assessment': view})
    attest_changed_source(example, source, value)
    result = execute(example)
    assert result.status == 'CONFLICT' and result.assessment.priority_status == 'CONFLICT'
    assert result.assessment.human_review_required


def test_authoritative_qpa_amount_conflicts_with_financial_context(example):
    value = example['values']['PY-05']
    from decimal import Decimal
    value = value.model_copy(update={'output': value.output.model_copy(update={'validated_qpa': Decimal('251.00')})})
    attest_changed_source(example, 'PY-05', value)
    result = execute(example)
    assert result.status == 'CONFLICT'
    assert any(f.code == 'qpa_financial_context_conflict' for f in result.findings)


@pytest.mark.parametrize('source', ['PY-07', 'PY-08', 'PY-11', 'PY-12'])
def test_tampered_nested_source_identity_or_snapshot_is_rejected(example, source):
    value = example['values'][source]
    if source == 'PY-07':
        view = value.assessment.model_copy(update={'line_item_id': uuid4()})
        value = value.model_copy(update={'assessment': view})
    elif source == 'PY-08':
        view = value.assessment.model_copy(update={'digest': '0' * 64})
        value = value.model_copy(update={'assessment': view})
    elif source == 'PY-11':
        group = value.assessment.assessment.proposed_groups[0].model_copy(update={'included_line_item_ids': [str(uuid4())]})
        output = value.assessment.assessment.model_copy(update={'proposed_groups': [group]})
        view = value.assessment.model_copy(update={'assessment': output})
        view = view.model_copy(update={'digest': snapshot_digest(view.model_dump(mode='python', exclude={'digest'}))})
        value = value.model_copy(update={'assessment': view})
    else:
        snapshot = value.evaluation_snapshot.model_copy(update={'input_digest': '0' * 64})
        value = value.model_copy(update={'evaluation_snapshot': snapshot})
    # Reattesting the payload alone cannot bypass intrinsic ownership/snapshot checks.
    attest_changed_source(example, source, value)
    result = execute(example)
    assert result.status == 'CONFLICT' and result.assessment.priority is None


def test_evidence_revoked_during_evaluation_is_not_returned_or_scored(example):
    calls = []

    def changing_visibility(subject, scope, refs, now):
        calls.append(refs)
        return len(calls) <= 5

    result = execute(example, evidence_verifier=changing_visibility)
    assert result.status == 'UNKNOWN' and result.assessment.overall_score is None
    assert restore_snapshot(result.upstream_snapshot)['assessments'] == {}


def test_missing_financial_context_does_not_hide_verified_overdue_routing(example):
    result = execute(example, py12=None)
    assert result.status == 'UNKNOWN' and result.assessment.priority is None
    # The synthetic verified deadline is overdue; no new deadline calculation occurs.
    assert result.assessment.escalation_required
    assert any('overdue' in reason.lower() for reason in result.assessment.escalation_reasons)


def test_pending_canonical_writes_are_never_flushed_by_reader(example):
    from app.modules.payer_preidr.py07_canonical_models import CanonicalOrganization
    with Session(example['engine']) as session:
        pending = CanonicalOrganization(organization_id=uuid4(), organization_name='Synthetic pending',
            organization_type='PAYER', is_active=True)
        session.add(pending)
        result = execute(example, records=None, session=session)
        assert result.status == 'UNKNOWN'
        assert pending in session.new


def test_provider_exception_does_not_leak_details_or_snapshot_facts(example):
    def unavailable(*args):
        raise RuntimeError('sensitive internal provider detail')

    result = execute(example, provider_verifier=unavailable)
    assert result.status == 'UNKNOWN'
    assert 'sensitive internal' not in result.model_dump_json()
    assert 'records' not in restore_snapshot(result.canonical_snapshot)


@pytest.mark.parametrize('status', ['UNKNOWN', 'CONFLICT'])
def test_real_governed_financial_findings_are_not_promoted_to_approval(example, status):
    from app.modules.payer_preidr.agents.py12_financial_exposure.governance_service import run_governed_py12
    from app.modules.payer_preidr.agents.py12_financial_exposure.canonical_adapter import read_canonical_financial_records
    runtime = example['runtime']
    from decimal import Decimal
    governance = runtime.governance if status == 'CONFLICT' else runtime.governance.model_copy(
        update={'released_bundle_digests': frozenset()})
    request = runtime.request if status == 'UNKNOWN' else runtime.request.model_copy(update={
        'financials': runtime.request.financials.model_copy(update={'remaining_disputed_amount': Decimal('999.00')})})
    with Session(example['engine']) as session:
        rows = read_canonical_financial_records(session, runtime.context.scope)
    governed = run_governed_py12(request, governance=governance, context=runtime.context,
        registry=runtime.registry, records=rows, py05=runtime.py05, py07=runtime.py07, py08=runtime.py08, py11=runtime.py11)
    assert governed.audit.evaluation_status == status
    value = example['values']['PY-12']
    view = value.assessment.model_copy(update=dict(assessment=governed.assessment,
        selection_status=governed.audit.selection_status, evaluation_status=governed.audit.evaluation_status,
        governance_digest=governed.audit.digest, canonical_digest=governed.audit.canonical_digest,
        upstream_digest=governed.audit.upstream_digest,
        summary=value.assessment.summary.model_copy(update={'reconciliation_status': status}),
        **(dict(bundle_id=None, bundle_version=None, bundle_digest=None, release_digest=None) if status == 'UNKNOWN' else {})))
    view = view.model_copy(update={'digest': snapshot_digest(view.model_dump(mode='python', exclude={'digest'}))})
    value = value.model_copy(update={'assessment': view, 'evaluation_snapshot': governed.audit})
    attest_changed_source(example, 'PY-12', value)
    result = execute(example)
    assert result.status == status and result.assessment.priority is None
    assert result.assessment.human_review_required


def test_provider_location_alone_is_not_financial_evidence(example):
    value = example['values']['PY-05']
    value = value.model_copy(update={'output': value.output.model_copy(update={'evidence_refs': []})})
    attest_changed_source(example, 'PY-05', value)
    result = execute(example)
    assert result.status == 'UNKNOWN' and result.assessment.priority is None
    assert any(f.code == 'upstream_evidence_unverified' for f in result.findings)


def test_provider_and_evidence_checked_before_and_after_and_post_canonical_revocation_fails_closed(example):
    provider_calls = []
    evidence_calls = []
    orig_provider = example['provider']
    orig_evidence = example['evidence']

    def counting_provider(subject, source, *args):
        provider_calls.append(source)
        return orig_provider(subject, source, *args)

    def counting_evidence(subject, scope, refs, now):
        evidence_calls.append(frozenset(refs))
        return orig_evidence(subject, scope, refs, now)

    ok = execute(example, provider_verifier=counting_provider, evidence_verifier=counting_evidence)
    assert ok.status == 'READY'
    for src in ('canonical', 'PY-05', 'PY-07', 'PY-08', 'PY-11', 'PY-12'):
        assert provider_calls.count(src) >= 2
    assert len(evidence_calls) >= 10

    canonical_calls = 0

    def revoke_canonical_post(subject, source, *args):
        nonlocal canonical_calls
        if source == 'canonical':
            canonical_calls += 1
            if canonical_calls > 1:
                return False
        return orig_provider(subject, source, *args)

    revoked = execute(example, provider_verifier=revoke_canonical_post)
    assert revoked.status == 'UNKNOWN'
    assert revoked.assessment.priority is None and revoked.assessment.overall_score is None
    assert 'records' not in restore_snapshot(revoked.canonical_snapshot)
    assert restore_snapshot(revoked.upstream_snapshot) == {}
    assert any(f.code == 'canonical_provider_revoked' for f in revoked.findings)


@pytest.mark.parametrize('source', ['PY-05', 'PY-07', 'PY-08', 'PY-11', 'PY-12'])
def test_per_source_revoked_evidence_not_retained_and_revoked_overdue_cannot_escalate(example, source):
    orig_evidence = example['evidence']
    target_refs = evidence_references(example['values'][source])
    calls = []

    def revoke_single_source_post(subject, scope, refs, now):
        calls.append(frozenset(refs))
        if len(calls) > 5 and frozenset(refs) == target_refs:
            return False
        return orig_evidence(subject, scope, refs, now)

    res = execute(example, evidence_verifier=revoke_single_source_post)
    assert res.status == 'UNKNOWN'
    assert res.assessment.priority is None and res.assessment.overall_score is None
    assessments = restore_snapshot(res.upstream_snapshot)['assessments']
    assert source not in assessments
    if source == 'PY-08':
        assert not res.assessment.escalation_required
        dim_map = {d.dimension.value: d.category for d in res.assessment.dimensions}
        assert dim_map['deadline_urgency'] == 'unknown'


def test_verified_overdue_preserved_alongside_conflict_without_score_or_priority(example):
    value = example['values']['PY-05']
    value = value.model_copy(update={'output': value.output.model_copy(update={'status': 'conflict', 'validated_qpa': None})})
    attest_changed_source(example, 'PY-05', value)
    res = execute(example)
    assert res.status == 'CONFLICT'
    assert res.assessment.priority_status == 'CONFLICT'
    assert res.assessment.priority is None and res.assessment.overall_score is None
    assert res.assessment.escalation_required
    assert any('overdue' in r.lower() for r in res.assessment.escalation_reasons)
