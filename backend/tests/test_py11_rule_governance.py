"""Artificial batching governance evidence only; no approved legal policy."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py11_batching import run_governed_py11
from app.modules.payer_preidr.agents.py11_batching.governance_schemas import (
    BatchRuleBundle, BatchRuleRegistry, BatchRuleSnapshot, TrustedBatchGovernanceContext,
    BatchEvaluationSnapshot, BatchBundleVersion, SourceReference, ArchivedSourceEvidence,
    snapshot_json, snapshot_digest, restore_snapshot,
)
from app.modules.payer_preidr.agents.py11_batching.governance_service import (
    freeze_batch_rule, register_batch_bundle, transition_batch_bundle, PRODUCTION_BATCH_REGISTRY,
)
from test_py11_scoped_integration import scenario, NOW

OWNER, APPROVER, REVIEWER = 'synthetic-batch-owner', 'synthetic-batch-approver', 'synthetic-source-reviewer'
APPROVED = datetime(2026,1,3,tzinfo=timezone.utc)
REVIEW_DUE = datetime(2027,1,1,tzinfo=timezone.utc)


def environment(scenario, *, body_changes=None, bundle_changes=None):
    source=SourceReference(source_url='https://synthetic.invalid/batch-fixture',
        source_sha256=sha256(b'Artificial batching fixture; not a legal source.').hexdigest(),
        pinpoint='synthetic arithmetic only',publication_date=date(2026,1,1))
    body=deepcopy(scenario['config']['rules'][0])
    body.update(source_reference=str(source.source_url),source_pinpoint=source.pinpoint,
        effective_from='2026-01-01',owner=OWNER,approver=APPROVER)
    body.update(body_changes or {})
    frozen=freeze_batch_rule(body,source)
    data=dict(bundle_id='synthetic-batching',version='v1',state='APPROVED',owner_reference=OWNER,
        approver_reference=APPROVER,approval_reference='synthetic-approval-evidence',approved_at=APPROVED,review_due_at=REVIEW_DUE,
        jurisdiction='CA',scope=dict(description='Synthetic plan only',constraints=(dict(field='plan_context.market',accepted_values=('synthetic-plan',)),)),
        effective_from=date(2026,1,1),applicability_date_basis='assessment_date',governing_timezone='America/Los_Angeles',rules=(frozen,))
    data.update(bundle_changes or {})
    bundle=BatchRuleBundle(**data)
    registry=BatchRuleRegistry(bundles=(bundle,))
    proof=ArchivedSourceEvidence(source_url=source.source_url,content_sha256=source.source_sha256,available=True,
        retrieved_at=datetime(2026,1,1,tzinfo=timezone.utc),reviewed_at=datetime(2026,1,2,tzinfo=timezone.utc),reviewed_by_reference=REVIEWER)
    policy=TrustedBatchGovernanceContext(evaluation_at=NOW,governing_timezone='America/Los_Angeles',
        expected_registry_digest=registry.digest,canonical_scope_digest=snapshot_digest(scenario['context'].scope),
        released_bundle_digests=frozenset({bundle.digest}),authorized_approver_references=frozenset({APPROVER}),
        authorized_source_reviewer_references=frozenset({REVIEWER}),source_evidence=(proof,),allow_test_fixtures=True,
        scope_facts=tuple(dict(field=field,availability='available',value=value,source_reference='synthetic-scope-snapshot',
            evidence_references=(reference,),observed_at=NOW-timedelta(hours=1),valid_until=NOW+timedelta(hours=1))
            for field,value,reference in (('jurisdiction_context.state','CA','synthetic-state-proof'),
                ('plan_context.market','synthetic-plan','synthetic-plan-proof'))),
        verified_scope_evidence_references=frozenset({'synthetic-state-proof','synthetic-plan-proof'}))
    return bundle,registry,policy


def run(scenario, env=None, **changes):
    _,registry,policy=env or environment(scenario)
    data={key:value for key,value in scenario.items() if key!='config'}
    payload=data.pop('payload')
    options=dict(registry=registry,governance=policy,**data)
    options.update(changes)
    return run_governed_py11(options.pop('payload',payload),**options)


def blocked(result, code=None):
    assert result.audit.selection_status in {'UNKNOWN','CONFLICT'}
    assert result.assessment.overall_status in {'UNKNOWN','CONFLICT'}
    assert not result.assessment.proposed_groups and result.human_review_required
    if code:
        assert code in {finding.code for finding in result.audit.findings}


def repolicy(policy, registry):
    return policy.model_copy(update={'expected_registry_digest':registry.digest,
        'released_bundle_digests':frozenset(bundle.digest for bundle in registry.bundles)})


def test_approved_scoped_execution_reuses_batching_and_retains_provenance(scenario):
    result=run(scenario)
    assert result.audit.selection_status=='SELECTED'
    assert result.assessment.proposed_groups
    assert result.assessment.ruleset_version=='synthetic-batching@v1'
    assert result.assessment.human_review_required  # Advisory pathways are not legal approval.
    assert 'synthetic-batch' in result.audit.selected_bundle_snapshot
    assert 'synthetic-py07-v1' in result.audit.upstream_snapshot
    assert 'exclusions' in result.audit.selected_bundle_snapshot
    assert result.is_submission_authorization is False


@pytest.mark.parametrize('field,empty', [('expected_registry_digest',None),('canonical_scope_digest',None),
    ('released_bundle_digests',frozenset()),('authorized_approver_references',frozenset()),
    ('authorized_source_reviewer_references',frozenset()),('source_evidence',()),
    ('verified_scope_evidence_references',frozenset()),('scope_facts',()),('governing_timezone',None)])
def test_approval_labels_alone_cannot_authorize_execution(scenario,field,empty):
    bundle,registry,policy=environment(scenario)
    blocked(run(scenario,(bundle,registry,policy.model_copy(update={field:empty}))))


@pytest.mark.parametrize('state', ['DRAFT','PENDING_APPROVAL','RETIRED'])
def test_nonapproved_bundle_states_cannot_execute(scenario,state):
    changes={'state':state}
    if state=='RETIRED': changes['retired_at']=NOW
    env=environment(scenario,bundle_changes=changes)
    blocked(run(scenario,env),'bundle_not_approved')


@pytest.mark.parametrize('field,value', [('review_due_at',NOW),('approved_at',NOW+timedelta(hours=1))])
def test_expired_or_future_approval_is_blocked(scenario,field,value):
    blocked(run(scenario,environment(scenario,bundle_changes={field:value})))


@pytest.mark.parametrize('field,value', [('available',False),('content_sha256','0'*64),
    ('source_url','https://synthetic.invalid/different'),('reviewed_by_reference','untrusted-reviewer'),
    ('reviewed_at',NOW+timedelta(seconds=1))])
def test_exact_reviewed_source_identity_and_time_are_required(scenario,field,value):
    b,r,p=environment(scenario)
    data=p.source_evidence[0].model_dump(mode='python'); data[field]=value
    proof=ArchivedSourceEvidence.model_validate(data)
    blocked(run(scenario,(b,r,p.model_copy(update={'source_evidence':(proof,)}))),'rule_source_unverified')


def test_conflicting_source_attestations_are_not_implicitly_superseded(scenario):
    b,r,p=environment(scenario)
    bad=p.source_evidence[0].model_copy(update={'available':False})
    blocked(run(scenario,(b,r,p.model_copy(update={'source_evidence':(*p.source_evidence,bad)}))),'rule_source_unverified')


def test_changed_source_hash_fails_even_with_same_approval_labels(scenario):
    b,r,p=environment(scenario)
    source=b.rules[0].source.model_copy(update={'source_sha256':'0'*64})
    frozen=BatchRuleSnapshot(rule_payload=b.rules[0].rule_payload,source=source)
    altered=b.model_copy(update={'rules':(frozen,)})
    registry=BatchRuleRegistry(bundles=(altered,))
    blocked(run(scenario,(altered,registry,p)),'registry_not_current')
    blocked(run(scenario,(altered,registry,repolicy(p,registry))),'rule_source_unverified')


def test_overlapping_released_bundles_are_ambiguous(scenario):
    b,r,p=environment(scenario)
    second=b.model_copy(update={'bundle_id':'another-bundle'})
    registry=BatchRuleRegistry(bundles=(b,second))
    result=run(scenario,(b,registry,repolicy(p,registry)))
    blocked(result,'ambiguous_applicable_batch_bundles')
    assert result.audit.selection_status=='CONFLICT'


def test_conflicting_rule_definitions_under_one_version_are_rejected(scenario):
    b,_,_=environment(scenario)
    data=b.rules[0].rule.model_dump(mode='python'); data['max_line_count']+=1
    second=b.model_copy(update={'bundle_id':'second','rules':(freeze_batch_rule(data,b.rules[0].source),)})
    with pytest.raises(ValidationError):
        BatchRuleRegistry(bundles=(b,second))
    b,r,p=environment(scenario)
    malformed=r.model_copy(update={'bundles':(b,second)})
    result=run(scenario,(b,malformed,p))
    blocked(result,'batch_registry_invalid')
    assert result.audit.rejected_registry_digest


def test_explicit_supersession_and_current_registry_prevent_version_replay(scenario):
    b,r,p=environment(scenario)
    newer=b.model_copy(update={'version':'v2','supersedes':('v1',)})
    current=BatchRuleRegistry(version='current',bundles=(b,newer))
    current_policy=repolicy(p,current)
    result=run(scenario,(newer,current,current_policy))
    assert result.audit.selection_status=='SELECTED' and result.assessment.ruleset_version.endswith('@v2')
    blocked(run(scenario,(b,r,current_policy)),'registry_not_current')
    requested=current_policy.model_copy(update={'requested_bundle':BatchBundleVersion(bundle_id=b.bundle_id,version='v1')})
    blocked(run(scenario,(b,current,requested)),'requested_bundle_superseded')


@pytest.mark.parametrize('field,update', [('availability','missing'),('availability','conflict'),
    ('valid_until',NOW),('evidence_references',()),('observed_at',NOW+timedelta(seconds=1))])
def test_scope_evidence_must_be_available_current_and_verified(scenario,field,update):
    b,r,p=environment(scenario)
    data=p.scope_facts[0].model_dump(mode='python'); data[field]=update
    if field=='availability': data['value']=None
    fact=type(p.scope_facts[0]).model_validate(data)
    blocked(run(scenario,(b,r,p.model_copy(update={'scope_facts':(fact,p.scope_facts[1])}))))


def test_caller_jurisdiction_labels_cannot_override_trusted_facts(scenario):
    payload=deepcopy(scenario['payload']); payload['jurisdiction_context']={'state':'NY'}
    blocked(run(scenario,payload=payload),'caller_scope_fact_mismatch')
    b,r,p=environment(scenario)
    caller=deepcopy(scenario['payload']); caller['jurisdiction_context']={'state':'CA'};caller['plan_context']={'market':'synthetic-plan'}
    blocked(run(scenario,(b,r,p.model_copy(update={'scope_facts':()})),payload=caller),'scope_fact_unavailable_or_unverified')


def test_canonical_records_remain_mandatory_before_rule_execution(scenario):
    records=scenario['records'].model_copy(update={'lines':()})
    blocked(run(scenario,records=records),'canonical_claim_or_line_unavailable')


def test_missing_upstream_is_advisory_until_required_by_released_rule(scenario):
    assert run(scenario,py07=(),py08=()).assessment.proposed_groups
    env=environment(scenario,body_changes={'upstream_requirements':({'source':'PY-08','allowed_statuses':['ON_TRACK']},)})
    result=run(scenario,env,py08=())
    assert result.audit.selection_status=='SELECTED'
    assert not result.assessment.proposed_groups and result.assessment.overall_status=='UNKNOWN'


def test_snapshot_is_immutable_and_response_copies_are_isolated(scenario):
    result=run(scenario)
    with pytest.raises(ValidationError): result.audit.result_snapshot='changed'
    result.assessment.proposed_groups.clear()
    assert result.assessment.proposed_groups
    bundle=BatchRuleBundle.model_validate(restore_snapshot(result.audit.selected_bundle_snapshot))
    bundle.rules[0].rule.grouping_criteria.clear()
    assert bundle.rules[0].rule.grouping_criteria


@pytest.mark.parametrize('name', ['input','registry','policy','canonical','upstream','selected_bundle','scoped_result','result'])
def test_snapshot_checksum_tampering_is_rejected(scenario,name):
    data=run(scenario).audit.model_dump(mode='python'); data[name+'_digest']='0'*64
    with pytest.raises(ValidationError): BatchEvaluationSnapshot.model_validate(data)


def test_workflow_requires_authenticated_owner_and_approver_and_never_reactivates(scenario):
    b,_,_=environment(scenario)
    draft=b.model_copy(update={'state':type(b.state)('DRAFT'),'approver_reference':None,'approval_reference':None,'approved_at':None,'review_due_at':None})
    initial=BatchRuleRegistry()
    args=dict(registry_version='r1',authenticated_subject=OWNER,recorded_at=APPROVED)
    with pytest.raises(PermissionError): register_batch_bundle(initial,draft,**{**args,'authenticated_subject':'other'})
    r1=register_batch_bundle(initial,draft,**args)
    pending=draft.model_copy(update={'state':type(b.state)('PENDING_APPROVAL')})
    r2=transition_batch_bundle(r1,pending,registry_version='r2',authenticated_subject=OWNER,recorded_at=APPROVED)
    with pytest.raises(PermissionError):
        transition_batch_bundle(r2,b,registry_version='r3',authenticated_subject=APPROVER,recorded_at=APPROVED)
    r3=transition_batch_bundle(r2,b,registry_version='r3',authenticated_subject=APPROVER,recorded_at=APPROVED,authorized_approver_references=frozenset({APPROVER}))
    retired=b.model_copy(update={'state':type(b.state)('RETIRED'),'retired_at':NOW})
    r4=transition_batch_bundle(r3,retired,registry_version='r4',authenticated_subject=APPROVER,recorded_at=NOW,authorized_approver_references=frozenset({APPROVER}))
    assert r4.history[-1].previous_registry_digest==r3.digest and len(r4.history)==4
    with pytest.raises(ValueError): transition_batch_bundle(r4,b,registry_version='r5',authenticated_subject=APPROVER,recorded_at=NOW,authorized_approver_references=frozenset({APPROVER}))


def test_policy_changes_require_new_rule_and_bundle_versions(scenario):
    b,_,_=environment(scenario)
    draft=b.model_copy(update={'state':type(b.state)('DRAFT')})
    registry=BatchRuleRegistry(bundles=(draft,))
    body=b.rules[0].rule.model_dump(mode='python');body['max_line_count']+=1
    changed=draft.model_copy(update={'state':type(b.state)('PENDING_APPROVAL'),'rules':(freeze_batch_rule(body,b.rules[0].source),)})
    with pytest.raises(ValueError): transition_batch_bundle(registry,changed,registry_version='changed',authenticated_subject=OWNER,recorded_at=NOW)


def test_production_registries_remain_empty(scenario):
    from app.modules.payer_preidr.agents.py11_batching.rules import PRODUCTION_BATCHING_RULES
    assert not PRODUCTION_BATCHING_RULES and not PRODUCTION_BATCH_REGISTRY.bundles
    b,_,p=environment(scenario)
    blocked(run(scenario,(b,PRODUCTION_BATCH_REGISTRY,repolicy(p,PRODUCTION_BATCH_REGISTRY))))


@pytest.mark.parametrize('change', ['scope-pin','scope-fact','canonical-report','upstream-scope','upstream-pin','input-fact'])
def test_rehashed_snapshots_still_require_consistent_scope_and_applicability(scenario,change):
    data=run(scenario).audit.model_dump(mode='python')
    target='policy' if change in {'scope-pin','scope-fact'} else 'canonical' if change=='canonical-report' else 'upstream' if change in {'upstream-scope','upstream-pin'} else 'input'
    value=restore_snapshot(data[target+'_snapshot'])
    if change=='scope-pin': value['canonical_scope_digest']='0'*64
    elif change=='scope-fact': value['scope_facts'][0]['value']='NY'
    elif change=='canonical-report': value={'unexpected':'replacement'}
    elif change=='upstream-scope': value['context']['scope']['lines'][0]['claim_id']=scenario['context'].scope.dispute_id
    elif change=='upstream-pin': value['context']['pins'][0]['payload_digest']='0'*64
    else: value['line_items'][0]['service_code']['value']='CONTRADICTORY'
    data[target+'_snapshot']=snapshot_json(value); data[target+'_digest']=snapshot_digest(value)
    with pytest.raises(ValidationError): BatchEvaluationSnapshot.model_validate(data)


def test_request_metadata_cannot_authorize_fixtures_or_governance(scenario):
    b,r,p=environment(scenario)
    payload=deepcopy(scenario['payload']);payload['plan_context']={'allow_test_fixtures':True,'approved':True}
    blocked(run(scenario,(b,r,p.model_copy(update={'allow_test_fixtures':False})),payload=payload),'fixture_execution_denied')
    blocked(run(scenario,(b,r,p),governance=p.model_dump(mode='python')),'trusted_governance_context_required')


@pytest.mark.parametrize('value', [True,1])
def test_rule_applicability_uses_typed_trusted_facts(scenario,value):
    env=environment(scenario,body_changes={'applicability_conditions':{'plan.synthetic_flag':True}})
    b,r,p=env
    data=p.scope_facts[0].model_dump(mode='python')
    data.update(field='plan_context.synthetic_flag',value=value,evidence_references=('synthetic-flag-proof',))
    fact=type(p.scope_facts[0]).model_validate(data)
    p=p.model_copy(update={'scope_facts':(*p.scope_facts,fact),'verified_scope_evidence_references':p.verified_scope_evidence_references|{'synthetic-flag-proof'}})
    if type(value) is bool:
        assert run(scenario,(b,r,p)).assessment.proposed_groups
    else:
        blocked(run(scenario,(b,r,p)),'rule_applicability_type_mismatch')


def test_known_other_jurisdiction_does_not_require_irrelevant_scope_facts(scenario):
    b,r,p=environment(scenario)
    other=b.model_copy(update={'bundle_id':'other','jurisdiction':'NY',
        'scope':type(b.scope)(description='Other scope',constraints=({'field':'plan_context.absent','accepted_values':('other',)},))})
    registry=BatchRuleRegistry(bundles=(b,other))
    assert run(scenario,(b,registry,repolicy(p,registry))).assessment.proposed_groups


def test_requested_rule_does_not_silently_require_other_rules_applicability(scenario):
    b,r,p=environment(scenario)
    body=b.rules[0].rule.model_dump(mode='python')
    body.update(rule_id='SECOND-FIXTURE',applicability_conditions={'plan.absent':'other'})
    changed=b.model_copy(update={'rules':(*b.rules,freeze_batch_rule(body,b.rules[0].source))})
    registry=BatchRuleRegistry(bundles=(changed,))
    p=repolicy(p,registry)
    blocked(run(scenario,(changed,registry,p)))
    payload=deepcopy(scenario['payload']); payload['requested_rule_id']=b.rules[0].rule.rule_id
    assert run(scenario,(changed,registry,p),payload=payload).assessment.proposed_groups


@pytest.mark.parametrize('day', ['before','after','mixed'])
def test_canonical_service_dates_control_effective_coverage(scenario,day):
    env=environment(scenario,body_changes={'applicability_date_basis':'service_date','effective_to':'2026-12-31'},
        bundle_changes={'applicability_date_basis':'service_date','effective_to':date(2026,12,31)})
    payload=deepcopy(scenario['payload']);records=scenario['records'].model_dump(mode='python')
    for i in range(2):
        when=date(2025,12,31) if day=='before' else date(2027,1,1) if day=='after' or i==1 else date(2026,11,9)
        payload['line_items'][i]['service_date']['value']=when.isoformat()
        records['lines'][i]['service_date']=when
    result=run(scenario,env,payload=payload,records=records)
    blocked(result,'mixed_line_effective_applicability' if day=='mixed' else 'effective_interval_not_applicable')


@pytest.mark.parametrize('url', ['http://synthetic.invalid/x','https://user:password@synthetic.invalid/x'])
def test_regulatory_source_locations_reject_unsafe_shapes(url):
    with pytest.raises(ValidationError): SourceReference(source_url=url,source_sha256='0'*64,pinpoint='synthetic',publication_date=date(2026,1,1))


def test_approval_cannot_precede_source_publication(scenario):
    with pytest.raises(ValidationError): environment(scenario,bundle_changes={'approved_at':datetime(2025,12,31,tzinfo=timezone.utc)})


def test_scope_pin_and_opaque_requested_versions_cannot_be_guessed(scenario):
    b,r,p=environment(scenario)
    blocked(run(scenario,(b,r,p.model_copy(update={'canonical_scope_digest':'0'*64}))),'governance_scope_not_bound')
    requested=BatchBundleVersion(bundle_id=b.bundle_id,version='not-released')
    blocked(run(scenario,(b,r,p.model_copy(update={'requested_bundle':requested}))))


@pytest.mark.parametrize('change', ['upstream','source','scope'])
def test_versioned_governed_requirements_cannot_change_during_transition(scenario,change):
    b,_,_=environment(scenario)
    draft=b.model_copy(update={'state':type(b.state)('DRAFT')})
    registry=BatchRuleRegistry(bundles=(draft,))
    updates={'state':type(b.state)('PENDING_APPROVAL')}
    if change=='scope': updates['jurisdiction']='NY'
    elif change=='source':
        source=b.rules[0].source.model_copy(update={'source_sha256':'0'*64})
        updates['rules']=(BatchRuleSnapshot(rule_payload=b.rules[0].rule_payload,source=source),)
    else:
        body=b.rules[0].rule.model_dump(mode='python')
        body['upstream_requirements']=({'source':'PY-07','allowed_statuses':['PASS']},)
        updates['rules']=(freeze_batch_rule(body,b.rules[0].source),)
    replacement=draft.model_copy(update=updates)
    with pytest.raises(ValueError): transition_batch_bundle(registry,replacement,registry_version='new',authenticated_subject=OWNER,recorded_at=NOW)


def test_registry_rejects_unknown_or_cyclic_supersession(scenario):
    b,_,_=environment(scenario)
    with pytest.raises(ValidationError): BatchRuleRegistry(bundles=(b.model_copy(update={'supersedes':('absent',)}),))
    first=b.model_copy(update={'supersedes':('v2',)})
    second=b.model_copy(update={'version':'v2','supersedes':('v1',)})
    with pytest.raises(ValidationError): BatchRuleRegistry(bundles=(first,second))


def test_approval_transition_rejects_plain_string_authorization(scenario):
    b,_,_=environment(scenario)
    pending=b.model_copy(update={'state':type(b.state)('PENDING_APPROVAL')})
    with pytest.raises(TypeError):
        transition_batch_bundle(BatchRuleRegistry(bundles=(pending,)),b,registry_version='r2',authenticated_subject=APPROVER,
            recorded_at=NOW,authorized_approver_references=APPROVER)


def test_governed_response_preserves_existing_downstream_contract(monkeypatch,scenario):
    from app.modules.payer_preidr.graph import orchestrator
    from test_payer_preidr_orchestrator import request
    governed=run(scenario)
    monkeypatch.setattr(orchestrator,'run_py11',lambda payload,config=None:governed.assessment)
    payload=request();payload.update(dispute_id=scenario['payload']['dispute_id'],correlation_id='corr-11')
    for field in ('py07_input','py08_input','py11_input','py12_input','py13_context','py15_context','py16_context'):
        payload[field].update(dispute_id=scenario['payload']['dispute_id'],correlation_id='corr-11')
    result=orchestrator.run_payer_orchestrator(payload)
    assert not result.agent_errors and result.py11_result==governed.assessment
    assert result.py13_result and result.py15_result and result.py16_result
    assert result.is_submission_authorization is False


def test_rejected_registry_budget_is_not_bypassed_by_audit_hashing(scenario,monkeypatch):
    from app.modules.payer_preidr.agents.py11_batching.schemas import MAX_REQUEST_BYTES
    b,r,p=environment(scenario)
    oversized=r.model_copy(update={'version':'x'*(MAX_REQUEST_BYTES+1)})
    original=BatchRuleRegistry.model_dump
    seen=[]
    def guarded(self,*args,**kwargs):
        if self is oversized:
            seen.append(True)
            raise AssertionError('Rejected payload must not be recursively serialized')
        return original(self,*args,**kwargs)
    monkeypatch.setattr(BatchRuleRegistry,'model_dump',guarded)
    blocked(run(scenario,(b,oversized,p)),'batch_registry_invalid')
    assert not seen


@pytest.mark.parametrize('url',['http://synthetic.invalid/x','https://user:password@synthetic.invalid/x'])
def test_archive_evidence_locations_are_validated_without_retaining_credentials(scenario,url):
    b,r,p=environment(scenario)
    proof=p.source_evidence[0].model_copy(update={'source_url':type(p.source_evidence[0].source_url)(url)})
    result=run(scenario,(b,r,p.model_copy(update={'source_evidence':(proof,)})))
    blocked(result)
    assert 'user:password' not in result.audit.policy_snapshot


def test_overlapping_rules_inside_an_approved_bundle_still_fail_closed(scenario):
    b,r,p=environment(scenario)
    body=b.rules[0].rule.model_dump(mode='python');body['rule_id']='SECOND-FIXTURE'
    changed=b.model_copy(update={'rules':(*b.rules,freeze_batch_rule(body,b.rules[0].source))})
    registry=BatchRuleRegistry(bundles=(changed,))
    result=run(scenario,(changed,registry,repolicy(p,registry)))
    assert result.audit.selection_status=='SELECTED'
    assert result.assessment.overall_status=='CONFLICT' and not result.assessment.proposed_groups
