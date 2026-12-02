"""Synthetic authenticated upstream assessments; no configured or live database."""
from copy import deepcopy
from datetime import timedelta
from uuid import UUID

import pytest

import test_py13_rule_governance as source
from test_py13_protected_api import env as canonical_env
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest
from app.modules.payer_preidr.agents.py13_dispute_triage import run_governed_py13
from app.modules.payer_preidr.py13_api_schemas import TriageAssessmentView
from app.modules.payer_preidr.py13_security import scope_key
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_scoped_py15, run_py15
from app.modules.payer_preidr.agents.py15_negotiation_strategy.integration_schemas import (
    CanonicalNegotiationRecords, PY13NegotiationContext, TrustedNegotiationContext, UpstreamNegotiationPin,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.upstream_adapter import evidence_references


@pytest.fixture(scope='module')
def trusted_stack():
    scope, rows, values, context, auths = source._upstream_stack()
    pv, ev = source._verifiers(auths)
    registry, _, governance = source._approved_registry_and_policy(scope)
    triage = run_governed_py13(source._request_payload(), context=context, records=rows,
        governance=governance, registry=registry, handling_inputs=source._handling_inputs(),
        provider_verifier=pv, evidence_verifier=ev, **{k.lower().replace('-', ''): v for k, v in values.items()})
    assert triage.selection_status == 'SELECTED' and triage.tier_status == 'ASSIGNED'
    audit = triage.audit
    data = dict(assessment_id=triage.assessment.assessment_id, dispute_id=scope.dispute_id,
        payer_organization_id=scope.caller_organization_id, scope=scope, scope_key=scope_key(scope),
        revision=1, actor_reference=source.SUBJECT, created_at=source.NOW,
        selection_status=triage.selection_status, priority_status=triage.assessment.priority_status,
        priority=triage.assessment.priority, tier_status=triage.tier_status, handling_tier=triage.handling_tier,
        assessment=triage.assessment, explanation=triage.explanation, governance_digest=audit.digest,
        canonical_digest=audit.canonical_digest, upstream_digest=audit.upstream_digest, runtime_digest='c'*64,
        bundle_id=registry.bundles[0].bundle_id, bundle_version=registry.bundles[0].version,
        bundle_digest=registry.bundles[0].digest, release_digest=triage.explanation.governance_lineage.release_digest)
    view = TriageAssessmentView(**data, digest='0'*64)
    view = view.model_copy(update={'digest':snapshot_digest(view.model_dump(mode='python',exclude={'digest'}))})
    envelope = PY13NegotiationContext(contract_version='py13-assessment-v1', source_reference='py13://synthetic',
                                      assessment=view, evaluation_snapshot=audit)
    pin = UpstreamNegotiationPin(source='PY-13', provider_reference='prov-PY-13',
        contract_version=envelope.contract_version, assessment_id=str(view.assessment_id),
        scope_digest=snapshot_digest(scope), payload_digest=snapshot_digest(envelope), snapshot_digest=view.digest,
        versions={'registry':audit.registry_digest, 'bundle':view.bundle_version,
                  'governance':view.governance_digest, 'runtime':view.runtime_digest},
        valid_until=source.NOW+timedelta(hours=1), verified_evidence_references=evidence_references(envelope))
    auths['PY-13'] = (pin.provider_reference, pin.assessment_id, pin.payload_digest, pin.snapshot_digest)
    provider_id = UUID('88888888-8888-8888-8888-888888888888')
    records = CanonicalNegotiationRecords(**rows.model_dump(), provider=dict(dispute_id=scope.dispute_id,
        provider_organization_id=provider_id, opposing_organization_type='PROVIDER', organization_type='PROVIDER', is_active=True))
    digest = snapshot_digest(records)
    auths['canonical'] = ('prov-canonical', str(scope.dispute_id), digest, digest)
    trusted = TrustedNegotiationContext(**context.model_dump(exclude={'pins'}),
        pins=tuple(p.model_dump() for p in (*context.pins, pin)))
    payload = {k:v for k,v in source._request_payload().items() if k in {
        'dispute_id','assessment_id','assessment_timestamp','correlation_id','claim_id','claim_number','payer_entity_reference'}}
    payload['provider_id'] = str(provider_id)
    return dict(payload=payload, context=trusted, records=records, auths=auths,
                values={**values,'PY-13':envelope})


@pytest.fixture
def example(trusted_stack):
    return deepcopy(trusted_stack)


def execute(example, **changes):
    pv, ev = source._verifiers(example['auths'])
    args = dict(context=example['context'], records=example['records'], provider_verifier=pv, evidence_verifier=ev)
    args.update({k.lower().replace('-',''):v for k,v in example['values'].items()})
    args.update(changes)
    return run_scoped_py15(example['payload'], **args)


def test_verified_six_sources_and_legacy_compatibility(example):
    result = execute(example)
    assert result.status == 'READY', result.findings
    assert result.handling_tier == 'TIER_1'
    assert result.assessment.financial_context is not None
    assert result.assessment.py13_triage_context.priority == 'LOW'
    assert result.assessment.strategy == 'NO_RECOMMENDATION'  # empty production policy
    assert not result.assessment.execution_authorized
    assert execute(example).model_dump() == result.model_dump()
    assert run_py15(example['payload']).dispute_id == example['payload']['dispute_id']


@pytest.mark.parametrize('source_name',['PY-05','PY-07','PY-08','PY-11','PY-12','PY-13'])
@pytest.mark.parametrize('mode',['missing','revoked','expired','tampered','version'])
def test_authoritative_upstream_failures_close_recommendations(example,source_name,mode):
    changes = {}
    if mode == 'missing':
        changes[source_name.lower().replace('-','')] = None
    elif mode == 'revoked':
        example['auths'].pop(source_name)
    else:
        field,value = {'expired':('valid_until',source.NOW),'tampered':('payload_digest','0'*64),
                       'version':('versions',{'obsolete':'version'})}[mode]
        example['context'] = example['context'].model_copy(update={'pins':tuple(
            p.model_copy(update={field:value}) if p.source == source_name else p for p in example['context'].pins)})
    result = execute(example, **changes)
    assert result.status in {'UNKNOWN','CONFLICT'}
    assert result.handling_tier is None and result.assessment.strategy == 'NO_RECOMMENDATION'
    assert result.assessment.offer_range.minimum is None
    assert result.assessment.initial_offer_recommendation.recommended_amount is None
    assert result.assessment.human_review_required


@pytest.mark.parametrize('kind',['provider','payer','claim','line','evidence','verifier','legacy'])
def test_canonical_evidence_and_legacy_replacements_are_rejected(example,kind):
    changes = {}
    if kind == 'provider':
        example['payload']['provider_id'] = str(UUID(int=123))
    elif kind in {'payer','claim','line'}:
        rows=example['records']
        group,field={'payer':('disputes','organization_id'),'claim':('claims','dispute_id'),
                     'line':('lines','dispute_claim_id')}[kind]
        changed=rows.model_copy(update={group:(getattr(rows,group)[0].model_copy(update={field:UUID(int=123)}),)})
        changes['records']=changed
    elif kind == 'evidence':
        changes['evidence_verifier']=lambda *args: False
    elif kind == 'verifier':
        changes['provider_verifier']=None
    else:
        example['payload']['py13_triage_context']=example['values']['PY-13'].assessment.assessment.model_copy(
            update={'priority':'HIGH'})
    result=execute(example,**changes)
    assert result.status != 'READY'
    assert result.assessment.strategy == 'NO_RECOMMENDATION'
    assert result.assessment.human_review_required


def test_revocation_during_evaluation_is_rechecked(example):
    pv,_=source._verifiers(example['auths'])
    calls=[]
    def verifier(*args):
        if args[1]=='PY-13':
            calls.append(args)
            return len(calls)==1 and pv(*args)
        return pv(*args)
    result=execute(example,provider_verifier=verifier)
    assert len(calls)==2 and result.status=='UNKNOWN'
    assert result.assessment.strategy=='NO_RECOMMENDATION'


def test_canonical_reader_uses_selects_only_and_rejects_pending_writes(canonical_env):
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from app.modules.payer_preidr.agents.py15_negotiation_strategy.canonical_adapter import read_canonical_records
    from app.modules.payer_preidr.py07_canonical_models import CanonicalDispute
    statements=[]
    engine=canonical_env['engine']
    def record(conn,cursor,statement,*args):
        statements.append(statement)
    event.listen(engine,'before_cursor_execute',record)
    try:
        with Session(engine) as session:
            rows=read_canonical_records(session,source._scope())
            assert rows.provider.dispute_id==source.DISPUTE_ID
            assert rows.provider.is_active
            session.add(CanonicalDispute(dispute_id=UUID(int=123)))
            with pytest.raises(ValueError,match='pending_writes'):
                read_canonical_records(session,source._scope())
        assert statements and all(s.lstrip().upper().startswith('SELECT') for s in statements)
    finally:
        event.remove(engine,'before_cursor_execute',record)


def test_same_organization_cannot_be_both_payer_and_provider(example):
    records=example['records']
    records=records.model_copy(update={'provider':records.provider.model_copy(update={
        'provider_organization_id':example['context'].scope.caller_organization_id})})
    result=execute(example,records=records)
    assert result.status=='CONFLICT'
    assert any(f.code=='provider_identity_mismatch' for f in result.findings)


@pytest.mark.parametrize('field,value',[
    ('handling_tier','TIER_3'),('scope_key','0'*64),('priority','HIGH'),('governance_digest','0'*64),
])
def test_reattested_py13_view_still_requires_governed_snapshot_alignment(example,field,value):
    envelope=example['values']['PY-13']
    view=envelope.assessment.model_copy(update={field:value})
    view=view.model_copy(update={'digest':snapshot_digest(view.model_dump(mode='python',exclude={'digest'}))})
    envelope=envelope.model_copy(update={'assessment':view})
    example['values']['PY-13']=envelope
    pin=example['context'].pins[-1].model_copy(update={'payload_digest':snapshot_digest(envelope),'snapshot_digest':view.digest})
    example['context']=example['context'].model_copy(update={'pins':(*example['context'].pins[:-1],pin)})
    example['auths']['PY-13']=(pin.provider_reference,pin.assessment_id,pin.payload_digest,pin.snapshot_digest)
    assert execute(example).status!='READY'
