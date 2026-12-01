"""Trusted opt-in governance around the unchanged scoped batching engine."""
from datetime import datetime
from zoneinfo import ZoneInfo

from .governance_schemas import (
    BatchRuleSnapshot, BatchRuleBundle, BatchRuleRegistry, BatchRegistryEvent,
    BatchEvaluationSnapshot, BatchGovernanceFinding, GovernedBatchResult,
    TrustedBatchGovernanceContext, GovernanceState, SourceReference,
    snapshot_json, snapshot_digest, restore_snapshot, aware,
)
from .schemas import BatchAssessmentRequest, BatchingRule, BatchingConfig, revalidate
from .integration_schemas import TrustedBatchContext
from .canonical_adapter import prepare_canonical_batch, read_canonical_records
from .scoped_integration import run_scoped_py11
from .upstream_adapter import clone, check_budget


PRODUCTION_BATCH_REGISTRY = BatchRuleRegistry()


def _blocked(request, findings):
    from .graph import _fallback
    from .schemas import BatchAssessmentResponse, AssessmentStatus, FindingStatus
    codes = [finding.code for finding in findings]
    result = BatchAssessmentResponse.model_validate(_fallback({'payload':request},codes or ['batch_governance_blocked']))
    result.human_review_reasons = list(dict.fromkeys(['batch_governance_blocked',*codes]))
    if any(finding.status=='CONFLICT' for finding in findings):
        result.overall_status = AssessmentStatus.CONFLICT
        for line in result.unassigned_line_items:
            line.status = FindingStatus.CONFLICT
    return result


def validated(model, value):
    return clone(model, value, allow_urls=True)


def freeze_batch_rule(rule, source):
    rule = revalidate(BatchingRule, rule)
    source = validated(SourceReference, source)
    return BatchRuleSnapshot(rule_payload=snapshot_json(rule), source=source)


def _criteria(bundle):
    data = bundle.model_dump(mode='python')
    for field in ('state', 'approver_reference', 'approval_reference', 'approved_at', 'review_due_at', 'retired_at', 'rules'):
        data.pop(field)
    bodies = [(item.rule.model_dump(exclude={'approval_status','approver','enabled'}), item.source) for item in bundle.rules]
    return snapshot_digest((data, bodies))


def _authorize(bundle, subject, now, approvers):
    aware(now)
    if not isinstance(approvers, frozenset) or any(type(value) is not str or not value.strip() for value in approvers):
        raise TypeError('trusted authorized approvers must be an immutable set of identities')
    if not isinstance(subject, str) or not subject.strip():
        raise PermissionError('an authenticated subject is required')
    if bundle.state in {GovernanceState.APPROVED, GovernanceState.RETIRED}:
        if subject not in approvers:
            raise PermissionError('approval/retirement requires a trusted authorized approver')
        if bundle.state == GovernanceState.APPROVED and (bundle.approver_reference != subject
                or bundle.approved_at > now or bundle.review_due_at <= now):
            raise PermissionError('approval identity/time is not current')
        if bundle.state == GovernanceState.RETIRED and bundle.retired_at != now:
            raise PermissionError('retirement must bind the recorded action time')
    elif subject != bundle.owner_reference:
        raise PermissionError('draft changes require the authenticated owner')


def register_batch_bundle(registry, bundle, *, registry_version, authenticated_subject, recorded_at):
    registry, bundle = validated(BatchRuleRegistry, registry), validated(BatchRuleBundle, bundle)
    if bundle.state != GovernanceState.DRAFT:
        raise ValueError('new workflow registrations must start as DRAFT')
    if not registry_version.strip() or registry_version in {registry.version,*(event.registry_version for event in registry.history)}:
        raise ValueError('a new explicit registry revision is required')
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError('registry history cannot move backwards')
    if any((b.bundle_id,b.version) == (bundle.bundle_id,bundle.version) for b in registry.bundles):
        raise ValueError('bundle identity/version already exists')
    _authorize(bundle, authenticated_subject, recorded_at, frozenset())
    event = BatchRegistryEvent(subject=authenticated_subject, recorded_at=recorded_at,
        previous_registry_digest=registry.digest, registry_version=registry_version, after_snapshot=snapshot_json(bundle))
    return BatchRuleRegistry(version=registry_version, bundles=(*registry.bundles,bundle), history=(*registry.history,event))


def transition_batch_bundle(registry, replacement, *, registry_version, authenticated_subject,
                            recorded_at, authorized_approver_references=frozenset()):
    registry, replacement = validated(BatchRuleRegistry, registry), validated(BatchRuleBundle, replacement)
    old = next((b for b in registry.bundles if (b.bundle_id,b.version)==(replacement.bundle_id,replacement.version)), None)
    transitions = {('DRAFT','PENDING_APPROVAL'),('PENDING_APPROVAL','DRAFT'),('PENDING_APPROVAL','APPROVED'),
        ('DRAFT','RETIRED'),('PENDING_APPROVAL','RETIRED'),('APPROVED','RETIRED')}
    if old is None or (old.state.value,replacement.state.value) not in transitions:
        raise ValueError('unsupported batching governance transition')
    if (not registry_version.strip() or registry_version in {registry.version,*(event.registry_version for event in registry.history)}
            or _criteria(old) != _criteria(replacement)):
        raise ValueError('transitions need a new revision and unchanged versioned criteria')
    if registry.history and recorded_at < registry.history[-1].recorded_at:
        raise ValueError('registry history cannot move backwards')
    _authorize(replacement, authenticated_subject, recorded_at, authorized_approver_references)
    event = BatchRegistryEvent(subject=authenticated_subject, recorded_at=recorded_at,
        previous_registry_digest=registry.digest, registry_version=registry_version,
        before_snapshot=snapshot_json(old), after_snapshot=snapshot_json(replacement))
    return BatchRuleRegistry(version=registry_version,
        bundles=tuple(replacement if b == old else b for b in registry.bundles), history=(*registry.history,event))


def authority_codes(bundle, policy):
    codes = []
    if bundle.state != GovernanceState.APPROVED:
        codes.append('bundle_not_approved')
    if bundle.digest not in policy.released_bundle_digests:
        codes.append('bundle_not_released')
    if bundle.approver_reference not in policy.authorized_approver_references:
        codes.append('approver_not_authorized')
    if bundle.approved_at is None or bundle.approved_at > policy.evaluation_at:
        codes.append('approval_missing_or_future')
    if bundle.review_due_at is None or bundle.review_due_at <= policy.evaluation_at:
        codes.append('approval_review_expired')
    if bundle.governing_timezone != policy.governing_timezone:
        codes.append('governing_timezone_not_bound')
    if any(item.rule.fixture_only for item in bundle.rules) and not policy.allow_test_fixtures:
        codes.append('fixture_execution_denied')
    for item in bundle.rules:
        matching = [e for e in policy.source_evidence if str(e.source_url) == str(item.source.source_url)
            and e.content_sha256 == item.source.source_sha256]
        if not matching or not all(e.available and e.reviewed_by_reference in policy.authorized_source_reviewer_references
                and e.reviewed_at is not None and e.retrieved_at <= e.reviewed_at <= policy.evaluation_at
                and e.retrieved_at.date() >= item.source.publication_date for e in matching):
            codes.append('rule_source_unverified')
    return list(dict.fromkeys(codes))


def _scope_request(request, policy):
    normalized = request.model_copy(deep=True)
    normalized.plan_context, normalized.jurisdiction_context = {}, {}
    for fact in policy.scope_facts:
        if (fact.availability == 'available' and fact.observed_at is not None and fact.valid_until is not None
                and fact.observed_at <= policy.evaluation_at < fact.valid_until
                and fact.evidence_references and set(fact.evidence_references) <= policy.verified_scope_evidence_references):
            namespace, field = fact.field.split('.')
            getattr(normalized, namespace)[field] = fact.value
    return normalized


def _applicability(bundle, request, original, policy):
    facts = {fact.field: fact for fact in policy.scope_facts}
    def field_state(path):
        fact = facts.get(path)
        if fact is not None and fact.availability == 'conflict':
            return None, ('CONFLICT','scope_fact_conflict')
        namespace, field = path.split('.')
        if field not in getattr(request, namespace):
            return None, ('UNKNOWN','scope_fact_unavailable_or_unverified')
        actual = getattr(request, namespace)[field]
        supplied = getattr(original, namespace).get(field)
        if isinstance(supplied, dict):
            if supplied.get('availability') == 'conflict':
                return None, ('CONFLICT','caller_scope_fact_conflict')
            supplied = supplied.get('value') if supplied.get('availability') != 'missing' else None
        if supplied is not None and (supplied != actual or type(supplied) is not type(actual)):
            return None, ('CONFLICT','caller_scope_fact_mismatch')
        return actual, None
    if bundle.jurisdiction != '*':
        state,error=field_state('jurisdiction_context.state')
        if error: return error
        if not isinstance(state,str): return 'UNKNOWN','jurisdiction_fact_invalid'
        if state != bundle.jurisdiction:
            return 'NOT_APPLICABLE','jurisdiction_not_applicable'
    for constraint in bundle.scope.constraints:
        value,error=field_state(constraint.field)
        if error: return error
        if value not in constraint.accepted_values:
            return 'NOT_APPLICABLE','scope_not_applicable'
    rules=[item.rule for item in bundle.rules if original.requested_rule_id in (None,item.rule.rule_id)]
    if not rules:
        return 'NOT_APPLICABLE','requested_rule_not_in_bundle'
    for rule in rules:
        for path,expected in rule.applicability_conditions.items():
            namespace, _, field = path.partition('.')
            if namespace not in {'jurisdiction','plan'} or not field or '.' in field:
                return 'UNKNOWN', 'unsupported_rule_applicability_path'
            value,error=field_state(('jurisdiction_context' if namespace == 'jurisdiction' else 'plan_context')+'.'+field)
            if error: return error
            if type(value) is not type(expected):
                return 'UNKNOWN','rule_applicability_type_mismatch'
    days = ([policy.evaluation_at.astimezone(ZoneInfo(bundle.governing_timezone)).date()]
        if bundle.applicability_date_basis.value == 'assessment_date' else [line.service_date.value for line in request.line_items])
    if any(day is None for day in days):
        return 'UNKNOWN', 'effective_date_basis_unavailable'
    inside = [bundle.effective_from <= day and (bundle.effective_to is None or day <= bundle.effective_to) for day in days]
    if not any(inside):
        return 'NOT_APPLICABLE', 'effective_interval_not_applicable'
    if not all(inside):
        return 'CONFLICT', 'mixed_line_effective_applicability'
    return 'APPLICABLE', 'bundle_applicable'


def _superseded(registry, policy):
    retired = set()
    for bundle in registry.bundles:
        if bundle.state == GovernanceState.APPROVED and bundle.digest in policy.released_bundle_digests:
            pending = [(bundle.bundle_id, version) for version in bundle.supersedes]
            while pending:
                key = pending.pop()
                if key in retired:
                    continue
                retired.add(key)
                parent = next(b for b in registry.bundles if (b.bundle_id,b.version)==key)
                pending.extend((parent.bundle_id, version) for version in parent.supersedes)
    return retired


def select_batch_bundle(registry, policy, prepared, original):
    normalized = _scope_request(prepared, policy)
    superseded = _superseded(registry, policy)
    matches, findings, uncertain = [], [], False
    def note(code, status='UNKNOWN', bundle=None):
        findings.append(BatchGovernanceFinding(code=code,status=status,
            bundle_id=bundle.bundle_id if bundle else None,bundle_version=bundle.version if bundle else None))
    requested = policy.requested_bundle
    if requested is not None and (requested.bundle_id,requested.version) in superseded:
        note('requested_bundle_superseded'); uncertain=True
    for bundle in registry.bundles:
        key = (bundle.bundle_id,bundle.version)
        if requested is not None and key != (requested.bundle_id,requested.version):
            continue
        if key in superseded:
            note('bundle_superseded','INFO',bundle)
            continue
        if bundle.digest not in policy.released_bundle_digests:
            note('bundle_not_released','UNKNOWN' if requested else 'INFO',bundle)
            continue
        state, code = _applicability(bundle,normalized,original,policy)
        if state == 'NOT_APPLICABLE':
            note(code,'INFO',bundle)
            continue
        if state != 'APPLICABLE':
            note(code,state,bundle); uncertain=True
            continue
        codes = authority_codes(bundle,policy)
        if codes:
            for code in codes: note(code,'UNKNOWN',bundle)
            uncertain=True
        else:
            matches.append(bundle)
    if len(matches)>1:
        note('ambiguous_applicable_batch_bundles','CONFLICT')
    if not matches:
        note('no_applicable_approved_released_bundle')
    selected = matches[0] if len(matches)==1 and not uncertain else None
    return selected, normalized, tuple(findings)


def run_governed_py11(payload, *, governance, context, registry=PRODUCTION_BATCH_REGISTRY,
                     records=None, session=None, py07=(), py08=()):
    findings, selected, scoped = [], None, None
    current_registry = PRODUCTION_BATCH_REGISTRY
    policy = None
    canonical, retained_upstream, input_data = {}, {}, {'rejected_input':True}
    rejected_registry_digest = None
    request = payload
    def note(code, status='UNKNOWN', bundle=None):
        findings.append(BatchGovernanceFinding(code=code,status=status,
            bundle_id=bundle.bundle_id if bundle else None,bundle_version=bundle.version if bundle else None))
    try:
        request = revalidate(BatchAssessmentRequest, payload)
        input_data = request
        try:
            current_registry = validated(BatchRuleRegistry, registry)
        except Exception:
            try:
                check_budget(registry,allow_urls=True)
                rejected_registry_digest = snapshot_digest(registry)
            except Exception:
                pass
            raise ValueError('batch_registry_invalid') from None
        if not isinstance(governance, TrustedBatchGovernanceContext):
            raise ValueError('trusted_governance_context_required')
        policy = validated(TrustedBatchGovernanceContext, governance)
        context = validated(TrustedBatchContext, context)
        if request.assessment_timestamp != policy.evaluation_at or context.evaluation_at != policy.evaluation_at:
            raise ValueError('trusted_evaluation_clock_mismatch')
        if policy.governing_timezone is None:
            raise ValueError('explicit_governing_timezone_required')
        if policy.canonical_scope_digest != snapshot_digest(context.scope):
            raise ValueError('governance_scope_not_bound')
        if current_registry.digest != policy.expected_registry_digest:
            raise ValueError('registry_not_current')
        if (records is None) == (session is None):
            raise ValueError('one_canonical_source_required')
        if session is not None:
            records = read_canonical_records(session, context.scope)
        prepared, ownership, rows = prepare_canonical_batch(request,context.scope,records,
            BatchingConfig(governing_timezone=policy.governing_timezone))
        canonical = {'scope':context.scope,'records':rows if prepared is not None else None,
            'records_digest':snapshot_digest(rows),'findings':ownership}
        if prepared is None:
            for finding in ownership:
                note(finding.code, 'CONFLICT' if finding.status == 'CONFLICT' else 'UNKNOWN')
        else:
            selected,normalized,selection_findings=select_batch_bundle(current_registry,policy,prepared,request)
            findings.extend(selection_findings)
            if selected is not None:
                cfg=BatchingConfig(ruleset_version=f'{selected.bundle_id}@{selected.version}',
                    rules=[item.rule for item in selected.rules],allow_test_fixtures=policy.allow_test_fixtures,
                    governing_timezone=selected.governing_timezone)
                scoped=run_scoped_py11(normalized,context=context,records=rows,py07=py07,py08=py08,config=cfg)
                response=scoped.assessment
                retained_upstream={'context':context,'scoped_upstream':restore_snapshot(scoped.upstream_snapshot)}
                canonical={'preflight':canonical,'scoped':restore_snapshot(scoped.canonical_snapshot)}
        if scoped is None:
            response=_blocked(request,findings)
    except Exception as exc:
        allowed={'trusted_governance_context_required','trusted_evaluation_clock_mismatch','explicit_governing_timezone_required',
            'governance_scope_not_bound','batch_registry_invalid','registry_not_current','one_canonical_source_required'}
        code=str(exc) if type(exc) is ValueError and str(exc) in allowed else 'batch_governance_unavailable'
        note(code)
        selected,scoped=None,None
        response=_blocked(request,findings)
    if policy is None:
        policy=TrustedBatchGovernanceContext(evaluation_at=response.assessment_timestamp)
    status='SELECTED' if selected is not None else 'CONFLICT' if any(f.status=='CONFLICT' for f in findings) else 'UNKNOWN'
    values={'input':input_data,'registry':current_registry,'policy':policy,'canonical':canonical,
        'upstream':retained_upstream,'selected_bundle':selected,'scoped_result':scoped,'result':response}
    audit=BatchEvaluationSnapshot(evaluation_at=policy.evaluation_at,selection_status=status,findings=tuple(findings),
        rejected_registry_digest=rejected_registry_digest,
        **{name+'_snapshot':snapshot_json(value) if value is not None else None for name,value in values.items()},
        **{name+'_digest':snapshot_digest(value) if value is not None else None for name,value in values.items()})
    return GovernedBatchResult(audit=audit)
