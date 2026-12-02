"""Server-only approved policy selection. Production registry intentionally empty."""
from zoneinfo import ZoneInfo

from ..py07_eligibility_pathway.governance_schemas import GovernanceState, snapshot_digest, snapshot_json, restore_snapshot
from ..py13_dispute_triage.upstream_adapter import clone
from .governance_schemas import (
    NegotiationPolicyBundle, NegotiationPolicyRegistry, NegotiationRegistryEvent,
    TrustedNegotiationGovernanceContext, NegotiationEvaluationSnapshot,
)
from .scoped_integration import run_scoped_py15
from .schemas import PY15Config, NegotiationAssessmentRequest, revalidate

PRODUCTION_NEGOTIATION_REGISTRY = NegotiationPolicyRegistry()


def authority_issues(bundle, context):
    issues=[]
    now=context.evaluation_at
    if bundle.state != GovernanceState.APPROVED:
        issues.append('policy_not_approved')
    if bundle.approver_reference not in context.authorized_approver_references or (
        bundle.approved_at is None or bundle.approved_at>now or bundle.review_due_at is None or bundle.review_due_at<=now
    ):
        issues.append('approval_not_current_or_authorized')
    if bundle.governing_timezone != context.governing_timezone:
        issues.append('governing_timezone_mismatch')
    releases=[r for r in context.release_records if (r.bundle_id,r.version)==(bundle.bundle_id,bundle.version)]
    if len(releases)!=1 or bundle.digest not in context.released_bundle_digests:
        issues.append('independent_release_missing')
    else:
        release=releases[0]
        if (release.bundle_digest!=bundle.digest or release.released_by_reference not in context.authorized_release_references
            or release.released_by_reference.strip().casefold() in {
                bundle.owner_reference.strip().casefold(),(bundle.approver_reference or '').strip().casefold()}
            or release.released_at>now or bundle.approved_at is None or release.released_at<bundle.approved_at):
            issues.append('release_not_independent_or_current')
    for src in bundle.sources:
        records=[s for s in context.source_evidence if str(s.source_url)==str(src.source_url)]
        if len(records)!=1 or not all(
            s.content_sha256==src.source_sha256 and s.available
            and s.reviewed_by_reference in context.authorized_source_reviewer_references
            and s.retrieved_at<=s.reviewed_at<=now for s in records
        ):
            issues.append('source_integrity_or_review_unavailable')
    config=bundle.config
    if config.allow_test_fixtures and not context.allow_test_fixtures:
        issues.append('fixture_execution_denied')
    return issues


def transition_negotiation_bundle(registry, replacement, *, registry_version, authenticated_subject,
                                  recorded_at, authorized_approvers=frozenset()):
    registry=clone(NegotiationPolicyRegistry,registry)
    replacement=clone(NegotiationPolicyBundle,replacement)
    old=next((b for b in registry.bundles if (b.bundle_id,b.version)==(replacement.bundle_id,replacement.version)),None)
    pair=(old.state.value if old else None,replacement.state.value)
    if pair not in {(None,'DRAFT'),('DRAFT','PENDING_APPROVAL'),('PENDING_APPROVAL','DRAFT'),
                    ('PENDING_APPROVAL','APPROVED'),('DRAFT','RETIRED'),('PENDING_APPROVAL','RETIRED'),('APPROVED','RETIRED')}:
        raise ValueError('unsupported governance transition')
    changed={'state','approver_reference','approval_reference','approved_at','review_due_at','retired_at'}
    if old is not None and old.model_dump(exclude=changed)!=replacement.model_dump(exclude=changed):
        raise ValueError('policy criteria changes require a new version')
    if replacement.state==GovernanceState.APPROVED:
        if authenticated_subject!=replacement.approver_reference or authenticated_subject not in authorized_approvers:
            raise ValueError('trusted checker approval required')
        if replacement.approved_at!=recorded_at:
            raise ValueError('approval clock mismatch')
    elif authenticated_subject!=replacement.owner_reference:
        raise ValueError('authenticated owner required')
    if registry_version in {registry.version,*(e.registry_version for e in registry.history)} or not registry_version.strip() or (
        registry.history and recorded_at<registry.history[-1].recorded_at
    ):
        raise ValueError('new ordered registry revision required')
    event=NegotiationRegistryEvent(subject=authenticated_subject,recorded_at=recorded_at,previous_digest=registry.digest,
        registry_version=registry_version,
        before_snapshot=snapshot_json(old) if old is not None else None,after_snapshot=snapshot_json(replacement))
    bundles=tuple(replacement if b==old else b for b in registry.bundles) if old is not None else (*registry.bundles,replacement)
    return NegotiationPolicyRegistry(version=registry_version,bundles=bundles,history=(*registry.history,event))


def run_governed_py15(payload, *, governance, registry=None, policy_verifier=None, **scoped_args):
    """All trust inputs originate in authenticated server providers, never API payloads."""
    context=clone(TrustedNegotiationGovernanceContext,governance)
    registry=clone(NegotiationPolicyRegistry,registry or PRODUCTION_NEGOTIATION_REGISTRY)
    payload=revalidate(NegotiationAssessmentRequest,payload)
    if 'config' in scoped_args:
        raise ValueError('governed execution cannot accept a caller policy configuration')
    baseline=run_scoped_py15(payload,config=PY15Config(),**scoped_args)
    codes=[]
    selected=None
    trusted=scoped_args['context']
    if isinstance(trusted,dict):
        from .integration_schemas import TrustedNegotiationContext
        trusted=clone(TrustedNegotiationContext,trusted)
    if context.evaluation_at!=baseline.evaluation_at or context.canonical_scope_digest!=snapshot_digest(trusted.scope):
        codes.append('governance_scope_or_clock_mismatch')
    if context.expected_registry_digest!=registry.digest:
        codes.append('registry_digest_mismatch')
    if baseline.status!='READY':
        codes.append('trusted_integration_unavailable')
    facts={f.field:f for f in context.scope_facts}
    active=[]
    for bundle in registry.bundles:
        today=context.evaluation_at.astimezone(ZoneInfo(bundle.governing_timezone)).date()
        if (str(trusted.scope.caller_organization_id) not in bundle.payer_references and '*' not in bundle.payer_references
            or today<bundle.effective_from or bundle.effective_to is not None and today>bundle.effective_to
            or baseline.handling_tier not in bundle.handling_tiers or authority_issues(bundle,context)):
            continue
        applies=True
        for constraint in bundle.scope.constraints:
            fact=facts.get(constraint.field)
            if (fact is None or fact.availability!='available' or fact.value not in constraint.accepted_values
                or fact.observed_at is None or fact.valid_until is None
                or not fact.observed_at<=context.evaluation_at<fact.valid_until
                or not fact.evidence_references
                or not set(fact.evidence_references)<=context.verified_scope_evidence_references):
                applies=False
        if applies:
            active.append(bundle)
    # A superseded version may never reactivate when its replacement becomes inactive.
    superseded={(b.bundle_id,v) for b in registry.bundles if b.state in {GovernanceState.APPROVED,GovernanceState.RETIRED}
                for v in b.supersedes}
    active=[b for b in active if (b.bundle_id,b.version) not in superseded]
    if len(active)!=1:
        codes.append('ambiguous_policy' if active else 'approved_applicable_policy_unavailable')
    elif context.requested_bundle is not None and (
        active[0].bundle_id,active[0].version)!=(context.requested_bundle.bundle_id,context.requested_bundle.version):
        codes.append('requested_policy_not_applicable')
    if not codes:
        candidate=active[0]
        def verified():
            try:
                refs=frozenset(ref for fact in context.scope_facts for ref in fact.evidence_references)
                evidence=scoped_args.get('evidence_verifier')
                return (policy_verifier is not None and policy_verifier(trusted.subject_reference,trusted.scope,
                    candidate.digest,snapshot_digest(context),context.evaluation_at) is True
                    and (not refs or evidence is not None and evidence(trusted.subject_reference,trusted.scope,
                        refs,context.evaluation_at) is True))
            except Exception:
                return False
        if verified():
            evaluated=run_scoped_py15(payload,config=candidate.config,**scoped_args)
            if evaluated.status=='READY' and verified():
                selected=candidate
                baseline=evaluated
            else:
                codes.append('policy_or_evidence_revoked')
        else:
            codes.append('policy_authority_unavailable')
    values={'input':payload,'registry':registry,'governance':context,'selected_bundle':selected,'scoped':baseline}
    return NegotiationEvaluationSnapshot(evaluation_at=context.evaluation_at,
        status='SELECTED' if selected else 'CONFLICT' if 'ambiguous_policy' in codes else 'UNKNOWN',
        explanation=tuple(codes or ['independently approved released policy applied; separate human approval required']),
        **{n+'_snapshot':snapshot_json(v) if v is not None else None for n,v in values.items()},
        **{n+'_digest':snapshot_digest(v) if v is not None else None for n,v in values.items()})


def verify_negotiation_evaluation_replay(snapshot):
    """Verify retained calculation deterministically; does not renew evidence or policy authority."""
    audit=clone(NegotiationEvaluationSnapshot,snapshot)
    if audit.status!='SELECTED':
        return audit
    from ..py13_dispute_triage.upstream_adapter import MODELS,FIELDS,describe
    from .integration_schemas import PY13NegotiationContext
    from .service import assess_negotiation
    request=restore_snapshot(audit.input_snapshot)
    envelopes=restore_snapshot(audit.scoped.upstream_snapshot)['assessments']
    for source,model in MODELS.items():
        request[FIELDS[source]]=describe(source,clone(model,envelopes[source]))['output']
    request['py13_triage_context']=clone(PY13NegotiationContext,envelopes['PY-13']).assessment.assessment
    bundle=clone(NegotiationPolicyBundle,restore_snapshot(audit.selected_bundle_snapshot))
    expected=assess_negotiation(revalidate(NegotiationAssessmentRequest,request),bundle.config)
    if snapshot_digest(expected)!=audit.scoped.assessment_digest:
        raise ValueError('negotiation calculation replay mismatch')
    return audit
