"""Synthetic negotiation releases; no real business policy or live registry is activated."""
from copy import deepcopy
from datetime import date,timedelta
from hashlib import sha256

import pytest
from pydantic import ValidationError

from test_py15_scoped_integration import trusted_stack, example
import test_py13_rule_governance as source
from test_py15_negotiation_strategy import config, strategy_rule, offer_rule, concession_rule, financial_authority
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import (
    snapshot_digest,snapshot_json,restore_snapshot,ArchivedSourceEvidence,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import SourceReference
from app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import PY15Config
from app.modules.payer_preidr.agents.py15_negotiation_strategy.governance_schemas import (
    NegotiationPolicyBundle,NegotiationPolicyRegistry,NegotiationReleaseRecord,
    TrustedNegotiationGovernanceContext,NegotiationEvaluationSnapshot,
)
from app.modules.payer_preidr.agents.py15_negotiation_strategy.governance_service import (
    PRODUCTION_NEGOTIATION_REGISTRY,run_governed_py15,transition_negotiation_bundle,
    verify_negotiation_evaluation_replay,
)
from app.modules.payer_preidr.agents.py13_dispute_triage.upstream_adapter import clone

URL='https://policy.example.gov/negotiation'
CONTENT=sha256(b'synthetic policy content').hexdigest()


def bundle(**changes):
    approved=source.NOW-timedelta(days=5)
    metadata=dict(owner='author',approver='checker',approval_reference='approval-1',approved_at=approved,
                  effective_from='2026-01-01',fixture_only=False,source_reference=URL,source_pinpoint='Section 1')
    authority=financial_authority(owner='author',approved_by='checker',approved_at=approved,
                                 fixture_only=False,source_reference=URL,effective_from='2026-01-01')
    cfg=PY15Config.model_validate(config(allow_test_fixtures=False,governing_timezone='UTC',
        negotiation_rules=[strategy_rule(**metadata,conditions=[
            {'field':'py07_status','any_of':['PASS']},
            {'field':'py08_overall_status','any_of':['ON_TRACK']},
            {'field':'py12_status','any_of':['PASS','NEEDS_REVIEW']},
        ])],
        offer_range_rules=[offer_rule(**metadata,financial_authority=authority)],
        concession_rules=[concession_rule(**metadata,financial_authority=authority)]))
    values=dict(bundle_id='negotiation-test',version='1',state='APPROVED',owner_reference='author',
        approver_reference='checker',approval_reference='approval-1',approved_at=approved,
        review_due_at=source.NOW+timedelta(days=30),payer_references=(str(source.PAYER_ORG),),
        scope=dict(description='Synthetic payer plan jurisdiction scope',constraints=(
            dict(field='jurisdiction_context.state',accepted_values=('TX',)),
            dict(field='plan_context.type',accepted_values=('PPO',)))),handling_tiers=('TIER_1',),
        effective_from=date(2026,1,1),governing_timezone='UTC',config_snapshot=snapshot_json(cfg),
        sources=(SourceReference(source_url=URL,source_sha256=CONTENT,pinpoint='Section 1',publication_date=date(2026,1,1)),))
    values.update(changes)
    return NegotiationPolicyBundle(**values)


@pytest.fixture
def governed(example):
    b=bundle()
    registry=NegotiationPolicyRegistry(version='synthetic-registry-1',bundles=(b,))
    release=NegotiationReleaseRecord(bundle_id=b.bundle_id,version=b.version,bundle_digest=b.digest,
        released_by_reference='releaser',release_reference='release-1',released_at=source.NOW-timedelta(days=4))
    context=TrustedNegotiationGovernanceContext(evaluation_at=source.NOW,governing_timezone='UTC',
        canonical_scope_digest=snapshot_digest(example['context'].scope),expected_registry_digest=registry.digest,
        released_bundle_digests=frozenset({b.digest}),release_records=(release,),
        authorized_approver_references=frozenset({'checker'}),authorized_release_references=frozenset({'releaser'}),
        authorized_source_reviewer_references=frozenset({'source-checker'}),
        source_evidence=(ArchivedSourceEvidence(source_url=URL,content_sha256=CONTENT,
            retrieved_at=source.NOW-timedelta(days=7),reviewed_at=source.NOW-timedelta(days=6),
            reviewed_by_reference='source-checker',available=True),),
        scope_facts=tuple(dict(field=f,value=v,availability='available',source_reference=str(source.DOC_SHARED),
            evidence_references=(str(source.DOC_SHARED),),observed_at=source.NOW-timedelta(hours=1),
            valid_until=source.NOW+timedelta(hours=1)) for f,v in [('jurisdiction_context.state','TX'),('plan_context.type','PPO')]),
        verified_scope_evidence_references=frozenset({str(source.DOC_SHARED)}))
    example.update(registry=registry,governance=context,bundle=b)
    return example


def execute(governed,**changes):
    pv,ev=source._verifiers(governed['auths'])
    args=dict(context=governed['context'],records=governed['records'],governance=governed['governance'],
        registry=governed['registry'],provider_verifier=pv,evidence_verifier=ev,
        policy_verifier=lambda subject,scope,digest,context_digest,now: (
            subject==source.SUBJECT and scope==governed['context'].scope and now==source.NOW
            and digest==governed['bundle'].digest and context_digest==snapshot_digest(governed['governance'])))
    args.update({k.lower().replace('-',''):v for k,v in governed['values'].items()})
    args.update(changes)
    return run_governed_py15(governed['payload'],**args)


def test_governed_policy_and_digest_verified_evaluation(governed):
    result=execute(governed)
    assert result.status=='SELECTED',result.explanation
    assert result.scoped.handling_tier=='TIER_1'
    assert result.assessment.strategy=='NEGOTIATE'
    assert result.assessment.offer_range.status=='AVAILABLE'
    assert not result.assessment.execution_authorized
    assert clone(NegotiationEvaluationSnapshot,result).digest==result.digest
    assert execute(governed).digest==result.digest
    assert verify_negotiation_evaluation_replay(result).digest==result.digest
    with pytest.raises(ValidationError):
        clone(NegotiationEvaluationSnapshot,result.model_copy(update={'scoped_digest':'0'*64}))


@pytest.mark.parametrize('kind',['empty','approval','release','release_independence','source','timezone','expired',
                               'tier','payer','plan','fact_expired','registry_digest','policy_verifier','revoked_during_eval'])
def test_inactive_untrusted_and_inapplicable_policies_never_recommend(governed,kind):
    changes={}
    ctx=governed['governance']
    if kind=='empty':
        changes['registry']=PRODUCTION_NEGOTIATION_REGISTRY
        ctx=ctx.model_copy(update={'expected_registry_digest':PRODUCTION_NEGOTIATION_REGISTRY.digest})
    elif kind=='approval':ctx=ctx.model_copy(update={'authorized_approver_references':frozenset()})
    elif kind=='release':ctx=ctx.model_copy(update={'release_records':()})
    elif kind=='release_independence':
        ctx=ctx.model_copy(update={'authorized_release_references':frozenset({'checker'}),
            'release_records':(ctx.release_records[0].model_copy(update={'released_by_reference':'checker'}),)})
    elif kind=='source':
        ctx=ctx.model_copy(update={'source_evidence':(ctx.source_evidence[0].model_copy(update={'content_sha256':'0'*64}),)})
    elif kind=='timezone':ctx=ctx.model_copy(update={'governing_timezone':'America/New_York'})
    elif kind in {'expired','tier','payer'}:
        b=governed['bundle'].model_copy(update={
            'expired':{'effective_to':date(2026,1,2)},'tier':{'handling_tiers':('TIER_3',)},
            'payer':{'payer_references':('other-payer',)}}[kind])
        # Re-freeze a coherent config interval for expiry tests.
        if kind=='expired':
            cfg=restore_snapshot(b.config_snapshot)
            for rules in (cfg['negotiation_rules'],cfg['offer_range_rules'],cfg['concession_rules']):
                for rule in rules:rule['effective_to']=date(2026,1,2)
            b=b.model_copy(update={'config_snapshot':snapshot_json(PY15Config.model_validate(cfg))})
        reg=NegotiationPolicyRegistry(version='changed',bundles=(b,))
        changes['registry']=reg
        ctx=ctx.model_copy(update={'expected_registry_digest':reg.digest})
    elif kind in {'plan','fact_expired'}:
        fact=ctx.scope_facts[-1].model_copy(update={'value':'HMO'} if kind=='plan' else {'valid_until':source.NOW})
        ctx=ctx.model_copy(update={'scope_facts':(*ctx.scope_facts[:-1],fact)})
    elif kind=='registry_digest':ctx=ctx.model_copy(update={'expected_registry_digest':'0'*64})
    elif kind=='policy_verifier':changes['policy_verifier']=None
    else:
        calls=[]
        def verifier(*args):
            calls.append(args)
            return len(calls)==1
        changes['policy_verifier']=verifier
    changes['governance']=ctx
    result=execute(governed,**changes)
    assert result.status!='SELECTED'
    assert result.assessment.strategy=='NO_RECOMMENDATION'
    assert result.assessment.initial_offer_recommendation.recommended_amount is None


def test_approved_overlapping_policies_are_ambiguous(governed):
    other=bundle(bundle_id='other')
    reg=NegotiationPolicyRegistry(version='overlap',bundles=(governed['bundle'],other))
    ctx=governed['governance']
    release=ctx.release_records[0].model_copy(update={'bundle_id':other.bundle_id,'bundle_digest':other.digest})
    ctx=ctx.model_copy(update={'expected_registry_digest':reg.digest,'release_records':(*ctx.release_records,release),
        'released_bundle_digests':ctx.released_bundle_digests|{other.digest}})
    result=execute(governed,registry=reg,governance=ctx)
    assert result.status=='CONFLICT' and 'ambiguous_policy' in result.explanation


def test_maker_checker_transitions_and_version_immutability(governed):
    approved=governed['bundle']
    draft=approved.model_copy(update={'state':'DRAFT','approver_reference':None,'approval_reference':None,
                                    'approved_at':None,'review_due_at':None})
    reg=transition_negotiation_bundle(NegotiationPolicyRegistry(),draft,registry_version='draft',
        authenticated_subject='author',recorded_at=source.NOW-timedelta(days=8))
    pending=draft.model_copy(update={'state':'PENDING_APPROVAL'})
    reg=transition_negotiation_bundle(reg,pending,registry_version='pending',authenticated_subject='author',
        recorded_at=source.NOW-timedelta(days=7))
    with pytest.raises(ValueError,match='checker'):
        transition_negotiation_bundle(reg,approved,registry_version='approved',authenticated_subject='author',
            recorded_at=approved.approved_at,authorized_approvers=frozenset({'author'}))
    final=transition_negotiation_bundle(reg,approved,registry_version='approved',authenticated_subject='checker',
        recorded_at=approved.approved_at,authorized_approvers=frozenset({'checker'}))
    assert final.bundles[0].state=='APPROVED' and len(final.history)==3
    with pytest.raises(ValueError):
        NegotiationPolicyRegistry(bundles=(approved,approved))
    assert PRODUCTION_NEGOTIATION_REGISTRY.bundles==()


def test_superseded_policy_cannot_reactivate_and_tampered_output_cannot_replay(governed):
    old=governed['bundle']
    retired=bundle(version='2',state='RETIRED',retired_at=source.NOW,supersedes=('1',))
    registry=NegotiationPolicyRegistry(version='superseded',bundles=(old,retired))
    context=governed['governance'].model_copy(update={'expected_registry_digest':registry.digest})
    result=execute(governed,registry=registry,governance=context)
    assert result.status=='UNKNOWN' and result.assessment.strategy=='NO_RECOMMENDATION'
    result=execute(governed)
    scoped=result.scoped
    response=scoped.assessment
    response.offer_range.maximum=response.offer_range.maximum+1
    altered=scoped.model_copy(update={'assessment_snapshot':snapshot_json(response),'assessment_digest':snapshot_digest(response)})
    tampered=result.model_copy(update={'scoped_snapshot':snapshot_json(altered),'scoped_digest':snapshot_digest(altered)})
    with pytest.raises(ValueError,match='replay mismatch'):
        verify_negotiation_evaluation_replay(tampered)
