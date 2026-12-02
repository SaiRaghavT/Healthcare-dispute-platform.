"""Transactional negotiation observations, immutable history and independent human decisions."""
from uuid import UUID,uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select,update

from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest,snapshot_json,restore_snapshot
from .agents.py13_dispute_triage.upstream_adapter import clone
from .agents.py15_negotiation_strategy.canonical_adapter import read_canonical_records,validate_canonical
from .agents.py15_negotiation_strategy.integration_schemas import CanonicalNegotiationScope
from .agents.py15_negotiation_strategy.governance_schemas import NegotiationEvaluationSnapshot,NegotiationPolicyBundle
from .agents.py15_negotiation_strategy.governance_service import run_governed_py15,verify_negotiation_evaluation_replay,authority_issues
from .py07_canonical_models import CanonicalDispute
from .py07_security import api_error,utc
from .py15_security import authorize,lock_dispute,scope_key,scope_members,member_key
from .py15_providers import NegotiationRuntime
from .py15_persistence_models import (
    PY15Assessment,PY15ScopeMember,PY15AssessmentHead,PY15PolicyBundle,PY15ReleaseRecord,
    PY15NegotiationSession,PY15NegotiationEvent,PY15Idempotency,PY15AuditEvent,
    PY15EvaluationSnapshotRecord,
)


def fail(code='negotiation_conflict',status=409):
    raise api_error(status,code,'Negotiation scope, state or trusted evidence is unavailable for this operation.')


def assessment_data(row,scope,audit):
    return dict(assessment_id=row.id,dispute_id=row.dispute_id,payer_organization_id=row.payer_organization_id,
        scope=scope,scope_key=row.scope_key,revision=row.revision,actor_reference=row.actor_reference,
        created_at=utc(row.created_at),governance_digest=audit.digest,selection_status=audit.status,
        assessment=audit.assessment,execution_authorized=False,payment_authorized=False)


def load_assessment(session,identifier):
    row=session.get(PY15Assessment,identifier,populate_existing=True)
    if row is None:fail('not_found',404)
    scope=clone(CanonicalNegotiationScope,restore_snapshot(row.scope_snapshot))
    audit=verify_negotiation_evaluation_replay(restore_snapshot(row.audit_snapshot))
    data=assessment_data(row,scope,audit)
    if (snapshot_digest(data)!=row.digest or row.scope_key!=scope_key(scope)
        or scope.dispute_id!=row.dispute_id or scope.caller_organization_id!=row.payer_organization_id
        or audit.assessment.assessment_id!=row.id or audit.assessment.dispute_id!=str(row.dispute_id)):
        fail('assessment_integrity',503)
    members=session.scalars(select(PY15ScopeMember).where(PY15ScopeMember.assessment_id==row.id)).all()
    expected={(member_key(c,l,cyc),c,l,cyc,row.dispute_id,row.scope_key) for c,l,cyc in scope_members(scope)}
    actual={(m.member_key,m.claim_id,m.line_id,m.cycle_id,m.dispute_id,m.scope_key) for m in members}
    if actual!=expected or len(members)!=len(expected):fail('assessment_scope_integrity',503)
    verify_policy_storage(session,audit)
    return row,scope,audit,{**data,'digest':row.digest}


def authorize_read(session,actor,scope,permission,now,grant_provider=None):
    return authorize(session,actor,scope,permission,now,conceal=True,provider=grant_provider)


def check_evidence(session,actor,scope,refs,now,provider):
    if provider is None:fail('evidence_authority_unavailable',503)
    try:allowed=provider(session,actor,scope,frozenset(refs),now)
    except Exception:fail('evidence_authority_unavailable',503)
    if allowed is not True:fail('evidence_access_denied',403)


def retained_refs(audit):
    from .py13_persistence_service import references
    return references(audit)


def checked_runtime(session,actor,scope,identifier,now,body,providers):
    runtime_provider,provider_verifier,evidence_provider,policy_verifier=providers
    if any(p is None for p in providers):fail('trusted_providers_unavailable',503)
    runtime=clone(NegotiationRuntime,runtime_provider(session,actor,scope,identifier,now,body))
    if (runtime.context.subject_reference!=actor or runtime.context.scope!=scope
        or runtime.request.dispute_id!=str(scope.dispute_id) or runtime.request.assessment_id!=identifier
        or runtime.request.assessment_timestamp!=now or runtime.context.evaluation_at!=now
        or runtime.governance.evaluation_at!=now):
        fail('runtime_scope_or_clock_mismatch',503)
    return runtime


def evaluate_runtime(session,actor,scope,runtime,now,providers,*,concession=None,counteroffer=None):
    _,provider_verifier,evidence_provider,policy_verifier=providers
    request=runtime.request
    if concession is not None:
        request=request.model_copy(update={'proposed_concession':concession})
    if counteroffer is not None:
        request=request.model_copy(update={'counteroffer':counteroffer})
    audit=run_governed_py15(request,context=runtime.context,session=session,governance=runtime.governance,
        registry=runtime.registry,provider_verifier=lambda *a:provider_verifier(session,*a),
        evidence_verifier=lambda subject,actual_scope,refs,at:evidence_provider(session,subject,actual_scope,refs,at),
        policy_verifier=lambda *a:policy_verifier(session,*a),
        **{k:getattr(runtime,k) for k in ('py05','py07','py08','py11','py12','py13')})
    check_evidence(session,actor,scope,retained_refs(audit),now,evidence_provider)
    return audit


def checked_time(now,clock):
    checked=clock() if clock is not None else now
    if checked.tzinfo is None or checked.utcoffset() is None or checked<now:fail('trusted_clock_changed',503)
    return utc(checked)


def transaction_authority(session,actor,scope,permission,runtime,audit,now,clock,providers,grant_provider,extra_refs=frozenset()):
    """Separate reproducible evaluation time from current authorization at commit/replay."""
    checked=checked_time(now,clock)
    authorize_read(session,actor,scope,permission,checked,grant_provider)
    check_evidence(session,actor,scope,retained_refs(audit)|extra_refs,checked,providers[2])
    if audit.status!='SELECTED':
        return  # A blocked diagnostic assessment carries no actionable recommendation.
    if any(pin.valid_until<=checked for pin in runtime.context.pins):fail('upstream_expired_during_operation')
    if runtime.py05.valid_until<=checked or runtime.py07.assessment.valid_until<=checked:
        fail('upstream_expired_during_operation')
    governance=runtime.governance.model_copy(update={'evaluation_at':checked})
    bundle=clone(NegotiationPolicyBundle,restore_snapshot(audit.selected_bundle_snapshot))
    if authority_issues(bundle,governance):fail('policy_expired_during_operation')
    zone=ZoneInfo(bundle.governing_timezone)
    if now.astimezone(zone).date()!=checked.astimezone(zone).date():fail('policy_date_boundary_changed')
    if any(f.valid_until is None or f.valid_until<=checked for f in governance.scope_facts):
        fail('applicability_expired_during_operation')
    _,provider,evidence,policy=providers
    records=read_canonical_records(session,scope)
    digest=snapshot_digest(records)
    if provider(session,actor,'canonical',runtime.context.canonical_provider_reference,scope,str(scope.dispute_id),
        digest,digest,checked) is not True:fail('canonical_authority_changed')
    for pin in runtime.context.pins:
        if provider(session,actor,pin.source,pin.provider_reference,scope,pin.assessment_id,
            pin.payload_digest,pin.snapshot_digest,checked) is not True:fail('upstream_authority_changed')
    if policy(session,actor,scope,bundle.digest,snapshot_digest(runtime.governance),checked) is not True:
        fail('policy_authority_changed')


def replay(session,actor,scope,key,operation,body):
    receipt=session.get(PY15Idempotency,(actor,scope_key(scope),key),populate_existing=True)
    if receipt is None:return None
    if receipt.operation!=operation or receipt.request_digest!=snapshot_digest(body):fail('idempotency_conflict')
    data=restore_snapshot(receipt.response_snapshot)
    if snapshot_digest(data)!=receipt.response_digest:fail('idempotency_integrity',503)
    return data


def receipt_and_audit(session,actor,scope,key,operation,body,result,resource,now):
    session.add(PY15Idempotency(subject=actor,scope_key=scope_key(scope),key=key,operation=operation,
        request_digest=snapshot_digest(body),response_snapshot=snapshot_json(result),response_digest=snapshot_digest(result)))
    identifier=uuid4()
    data=dict(id=identifier,dispute_id=scope.dispute_id,scope_key=scope_key(scope),subject=actor,
        operation=operation,resource_id=resource,created_at=now,response_digest=snapshot_digest(result))
    session.add(PY15AuditEvent(**{k:data[k] for k in ('id','dispute_id','scope_key','subject','operation','resource_id','created_at')},
        snapshot=snapshot_json(data),digest=snapshot_digest(data)))


def persist_policy(session,audit):
    if audit.selected_bundle_snapshot is None:return
    bundle=clone(NegotiationPolicyBundle,restore_snapshot(audit.selected_bundle_snapshot))
    existing=session.scalar(select(PY15PolicyBundle).where(PY15PolicyBundle.bundle_id==bundle.bundle_id,
        PY15PolicyBundle.version==bundle.version,PY15PolicyBundle.state==bundle.state.value))
    if existing is not None and existing.digest!=bundle.digest:fail('immutable_policy_version_conflict')
    row=session.get(PY15PolicyBundle,bundle.digest)
    if row is None:
        session.add(PY15PolicyBundle(digest=bundle.digest,bundle_id=bundle.bundle_id,version=bundle.version,
            state=bundle.state.value,snapshot=audit.selected_bundle_snapshot))
        session.flush()
    elif (row.snapshot!=audit.selected_bundle_snapshot or row.bundle_id!=bundle.bundle_id
          or row.version!=bundle.version or row.state!=bundle.state.value):fail('policy_storage_integrity',503)
    governance=restore_snapshot(audit.governance_snapshot)
    for release in governance['release_records']:
        if release['bundle_digest']!=bundle.digest:continue
        digest=snapshot_digest(release)
        record=session.get(PY15ReleaseRecord,digest)
        if record is None:
            session.add(PY15ReleaseRecord(digest=digest,bundle_digest=bundle.digest,snapshot=snapshot_json(release)))
        elif record.bundle_digest!=bundle.digest or record.snapshot!=snapshot_json(release):fail('release_storage_integrity',503)


def verify_policy_storage(session,audit):
    if audit.selected_bundle_snapshot is None:return
    bundle=clone(NegotiationPolicyBundle,restore_snapshot(audit.selected_bundle_snapshot))
    row=session.get(PY15PolicyBundle,bundle.digest,populate_existing=True)
    if row is None or (row.snapshot,row.bundle_id,row.version,row.state)!=(
        audit.selected_bundle_snapshot,bundle.bundle_id,bundle.version,bundle.state.value):fail('policy_storage_integrity',503)
    context=restore_snapshot(audit.governance_snapshot)
    for release in context['release_records']:
        if release['bundle_digest']!=bundle.digest:continue
        row=session.get(PY15ReleaseRecord,snapshot_digest(release),populate_existing=True)
        if row is None or row.bundle_digest!=bundle.digest or row.snapshot!=snapshot_json(release):fail('release_storage_integrity',503)


def persist_evaluation(session,assessment,scope,audit):
    record=session.get(PY15EvaluationSnapshotRecord,audit.digest)
    if record is not None:
        if record.assessment_id!=assessment.id or record.audit_snapshot!=snapshot_json(audit):fail('evaluation_storage_integrity',503)
        return
    session.add(PY15EvaluationSnapshotRecord(digest=audit.digest,assessment_id=assessment.id,dispute_id=scope.dispute_id,
        scope_key=scope_key(scope),evaluation_at=audit.evaluation_at,audit_snapshot=snapshot_json(audit)))


def load_evaluation(session,digest,assessment):
    record=session.get(PY15EvaluationSnapshotRecord,digest,populate_existing=True)
    if record is None or (record.assessment_id,record.dispute_id,record.scope_key)!=(assessment.id,assessment.dispute_id,assessment.scope_key):
        fail('evaluation_scope_integrity',503)
    audit=verify_negotiation_evaluation_replay(restore_snapshot(record.audit_snapshot))
    if audit.digest!=record.digest or audit.evaluation_at!=utc(record.evaluation_at):fail('evaluation_storage_integrity',503)
    return audit


def assess_op(session,actor,dispute_id,body,key,now,providers,grant_provider=None,clock=None):
    try:
        lock_dispute(session,dispute_id)
        dispute=session.get(CanonicalDispute,dispute_id,populate_existing=True)
        if dispute is None:fail('not_found',404)
        scope=CanonicalNegotiationScope(dispute_id=dispute_id,caller_organization_id=dispute.organization_id,
            claims=tuple(sorted(body.claims,key=lambda c:str(c.claim_id))),negotiation_cycle_id=body.negotiation_cycle_id)
        authorize_read(session,actor,scope,'assessment.execute',now,grant_provider)
        identifier=uuid4()
        runtime=checked_runtime(session,actor,scope,identifier,now,body,providers)
        audit=evaluate_runtime(session,actor,scope,runtime,now,providers)
        previous=replay(session,actor,scope,key,'assessment.execute',body)
        if previous is not None:
            _,original_scope,original_audit,_=load_assessment(session,previous['assessment_id'])
            if original_scope!=scope:fail('idempotency_scope_changed')
            if original_audit.status=='SELECTED':
                if (audit.status!='SELECTED' or original_audit.selected_bundle_digest!=audit.selected_bundle_digest
                    or original_audit.scoped.canonical_digest!=audit.scoped.canonical_digest):
                    fail('idempotency_authority_changed')
                old_sources=restore_snapshot(original_audit.scoped.upstream_snapshot)['assessments']
                new_sources=restore_snapshot(audit.scoped.upstream_snapshot)['assessments']
                if snapshot_digest(old_sources)!=snapshot_digest(new_sources):fail('idempotency_upstream_changed')
            transaction_authority(session,actor,scope,'assessment.execute',runtime,audit,now,clock,providers,grant_provider,
                retained_refs(original_audit))
            session.rollback()
            return previous
        head=session.get(PY15AssessmentHead,(dispute_id,scope_key(scope)),populate_existing=True)
        if (head.revision if head else 0)!=body.expected_head_revision or (head.digest if head else None)!=body.expected_head_digest:
            fail('stale_assessment_head')
        if head is not None:load_assessment(session,head.assessment_id)
        row=PY15Assessment(id=identifier,dispute_id=dispute_id,payer_organization_id=scope.caller_organization_id,
            scope_key=scope_key(scope),revision=body.expected_head_revision+1,actor_reference=actor,created_at=now,
            scope_snapshot=snapshot_json(scope),audit_snapshot=snapshot_json(audit),digest='')
        data=assessment_data(row,scope,audit)
        row.digest=snapshot_digest(data)
        session.add(row)
        persist_policy(session,audit)
        session.flush()
        persist_evaluation(session,row,scope,audit)
        for c,l,cyc in scope_members(scope):
            session.add(PY15ScopeMember(assessment_id=identifier,member_key=member_key(c,l,cyc),dispute_id=dispute_id,
                scope_key=row.scope_key,claim_id=c,line_id=l,cycle_id=cyc))
        if head is None:
            session.add(PY15AssessmentHead(dispute_id=dispute_id,scope_key=row.scope_key,assessment_id=identifier,
                revision=row.revision,digest=row.digest))
        else:
            result=session.execute(update(PY15AssessmentHead).where(PY15AssessmentHead.dispute_id==dispute_id,
                PY15AssessmentHead.scope_key==row.scope_key,PY15AssessmentHead.revision==body.expected_head_revision,
                PY15AssessmentHead.digest==body.expected_head_digest).values(assessment_id=identifier,revision=row.revision,digest=row.digest))
            if result.rowcount!=1:fail('stale_assessment_head')
        view={**data,'digest':row.digest}
        receipt_and_audit(session,actor,scope,key,'assessment.execute',body,view,identifier,now)
        session.flush()
        authorize_read(session,actor,scope,'assessment.execute',now,grant_provider)
        # Recheck current provider/evidence/policy authorization at the commit boundary.
        final=evaluate_runtime(session,actor,scope,runtime,now,providers)
        if final.digest!=audit.digest:fail('evidence_changed_during_transaction')
        transaction_authority(session,actor,scope,'assessment.execute',runtime,final,now,clock,providers,grant_provider)
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def history(session,row):
    events=session.scalars(select(PY15NegotiationEvent).where(PY15NegotiationEvent.session_id==row.id)
        .order_by(PY15NegotiationEvent.revision).execution_options(populate_existing=True)).all()
    digest='0'*64
    result=[]
    for revision,event in enumerate(events,1):
        data=restore_snapshot(event.snapshot)
        columns=dict(id=event.id,session_id=event.session_id,dispute_id=event.dispute_id,revision=event.revision,
            event_type=event.event_type,actor_reference=event.actor_reference,created_at=utc(event.created_at),previous_digest=event.previous_digest)
        if (event.revision!=revision or event.previous_digest!=digest or snapshot_digest(data)!=event.digest
            or any(data.get(k)!=v for k,v in columns.items())):fail('history_integrity',503)
        result.append({**data,'digest':event.digest})
        digest=event.digest
    if len(result)!=row.revision or digest!=row.digest:fail('session_head_integrity',503)
    if not result or (result[0]['actor_reference'],result[0]['created_at'],result[0]['assessment_id'])!=(
        row.actor_reference,utc(row.created_at),row.assessment_id):fail('session_identity_integrity',503)
    return result


def append_event(session,row,actor,event_type,body,now,*,extra=None):
    data=dict(id=uuid4(),session_id=row.id,dispute_id=row.dispute_id,assessment_id=row.assessment_id,
        revision=row.revision+1,event_type=event_type,actor_reference=actor,created_at=now,previous_digest=row.digest,
        body=body.model_dump(mode='python') if hasattr(body,'model_dump') else body,details=extra or {},
        execution_authorized=False,payment_authorized=False,send_authorized=False)
    digest=snapshot_digest(data)
    session.add(PY15NegotiationEvent(**{k:data[k] for k in ('id','session_id','dispute_id','revision','event_type',
        'actor_reference','created_at','previous_digest')},snapshot=snapshot_json(data),digest=digest))
    return {**data,'digest':digest}


def open_session_op(session,actor,dispute_id,body,key,now,providers,grant_provider=None,clock=None):
    try:
        lock_dispute(session,dispute_id)
        assessment,scope,audit,_=load_assessment(session,body.assessment_id)
        if assessment.dispute_id!=dispute_id:fail('not_found',404)
        authorize_read(session,actor,scope,'session.create',now,grant_provider)
        check_evidence(session,actor,scope,retained_refs(audit),now,providers[2])
        if body.assessment_digest!=assessment.digest:fail('assessment_digest_mismatch')
        current=checked_runtime(session,actor,scope,uuid4(),now,body,providers)
        fresh=evaluate_runtime(session,actor,scope,current,now,providers)
        if fresh.status!='SELECTED' or fresh.selected_bundle_digest!=audit.selected_bundle_digest:fail('current_policy_unavailable')
        previous=replay(session,actor,scope,key,'session.create',body)
        if previous is not None:
            transaction_authority(session,actor,scope,'session.create',current,fresh,now,clock,providers,grant_provider)
            session.rollback()
            return previous
        row=PY15NegotiationSession(id=uuid4(),dispute_id=dispute_id,scope_key=scope_key(scope),assessment_id=assessment.id,
            actor_reference=actor,created_at=now,revision=0,digest='0'*64)
        session.add(row)
        # The first event is created before flushing the positive-revision session constraint.
        view=append_event(session,row,actor,'SESSION_OPEN',body,now,extra={'current_governance_digest':fresh.digest})
        row.revision=1
        row.digest=view['digest']
        session.flush([row])
        session.flush()
        persist_evaluation(session,assessment,scope,fresh)
        receipt_and_audit(session,actor,scope,key,'session.create',body,view,row.id,now)
        session.flush()
        authorize_read(session,actor,scope,'session.create',now,grant_provider)
        if evaluate_runtime(session,actor,scope,current,now,providers).digest!=fresh.digest:fail('evidence_changed_during_transaction')
        transaction_authority(session,actor,scope,'session.create',current,fresh,now,clock,providers,grant_provider)
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


PERMISSIONS={'ROUND_OPEN':'offer.record','OFFER_RECORDED':'offer.record','COUNTEROFFER_RECORDED':'counteroffer.record',
    'CONCESSION_EVALUATED':'concession.evaluate','HUMAN_DECISION':'decision.record',
    'COMMUNICATION_RECORDED':'communication.record','OUTCOME_RECORDED':'outcome.record'}


def mutation_op(session,actor,identifier,event_type,body,key,now,providers,grant_provider=None,clock=None):
    try:
        row=session.get(PY15NegotiationSession,identifier,populate_existing=True)
        if row is None:fail('not_found',404)
        dispute_id=row.dispute_id
        session.rollback()  # discard the discovery read before acquiring the write transaction lock
        lock_dispute(session,dispute_id)
        row=session.get(PY15NegotiationSession,identifier,populate_existing=True)
        assessment,scope,audit,_=load_assessment(session,row.assessment_id)
        permission=PERMISSIONS[event_type]
        authorize_read(session,actor,scope,permission,now,grant_provider)
        events=history(session,row)
        historical_refs=retained_refs(audit)
        for event in events:
            historical_refs=historical_refs|retained_refs(load_evaluation(session,event['details']['current_governance_digest'],assessment))
        if body.assessment_digest!=assessment.digest:fail('assessment_digest_mismatch')
        check_evidence(session,actor,scope,historical_refs|frozenset(body.evidence_references),now,providers[2])
        current=checked_runtime(session,actor,scope,uuid4(),now,body,providers)
        concession=getattr(body,'concession',None)
        target=None
        if event_type=='HUMAN_DECISION':
            target=next((e for e in events if e['id']==body.target_event_id),None)
            if target is None or target['event_type'] not in {'OFFER_RECORDED','CONCESSION_EVALUATED'}:fail('invalid_decision_target')
            if target['event_type']=='CONCESSION_EVALUATED':
                from .agents.py15_negotiation_strategy.schemas import ConcessionRequest
                concession=ConcessionRequest.model_validate(target['body']['concession'])
        counteroffer=getattr(body,'counteroffer',None)
        fresh=evaluate_runtime(session,actor,scope,current,now,providers,concession=concession,counteroffer=counteroffer)
        if fresh.status!='SELECTED' or fresh.selected_bundle_digest!=audit.selected_bundle_digest:fail('current_policy_unavailable')
        if event_type=='OFFER_RECORDED':validate_offer(fresh,body.amount)
        if event_type=='HUMAN_DECISION':
            if actor in {assessment.actor_reference,target['actor_reference']}:fail('maker_checker_required',403)
            if body.decision=='APPROVE':
                if target['event_type']=='OFFER_RECORDED':
                    from .agents.py15_negotiation_strategy.schemas import ConcessionRequest
                    validate_offer(fresh,ConcessionRequest.model_validate(target['body']['amount']))
                elif fresh.assessment.concession_assessment is None or fresh.assessment.concession_assessment.permitted is not True:
                    fail('concession_not_permitted')
        previous=replay(session,actor,scope,key,event_type,body)
        if previous is not None:
            transaction_authority(session,actor,scope,permission,current,fresh,now,clock,providers,grant_provider,
                historical_refs|frozenset(body.evidence_references))
            session.rollback()
            return previous
        if body.expected_revision!=row.revision or body.expected_digest!=row.digest:fail('stale_session_head')
        if any(e['event_type']=='OUTCOME_RECORDED' and e['body']['outcome']!='UNRESOLVED' for e in events):fail('session_closed')
        if now<events[-1]['created_at']:fail('history_clock_reversed')
        rounds=[e for e in events if e['event_type']=='ROUND_OPEN']
        if event_type=='ROUND_OPEN':
            if body.round_number!=(rounds[-1]['body']['round_number']+1 if rounds else 1) or any(
                e['body']['round_id']==body.round_id for e in rounds):fail('round_chronology_conflict')
        elif hasattr(body,'round_id') or event_type=='COUNTEROFFER_RECORDED':
            item=body.counteroffer if event_type=='COUNTEROFFER_RECORDED' else body
            if not rounds or (item.round_id,item.round_number)!=(rounds[-1]['body']['round_id'],rounds[-1]['body']['round_number']):fail('round_not_current')
            if event_type=='COUNTEROFFER_RECORDED' and item.timestamp>now:fail('counteroffer_in_future')
            if event_type=='COUNTEROFFER_RECORDED' and item.timestamp<rounds[-1]['created_at']:fail('counteroffer_before_round')
        extra={'current_governance_digest':fresh.digest}
        if event_type=='COUNTEROFFER_RECORDED':
            extra['counteroffer_evaluation']=fresh.assessment.counteroffer_evaluation
        if event_type=='OFFER_RECORDED':validate_offer(fresh,body.amount)
        if event_type=='CONCESSION_EVALUATED':
            extra['concession_assessment']=fresh.assessment.concession_assessment
        if event_type=='HUMAN_DECISION':
            if actor in {assessment.actor_reference,target['actor_reference']}:
                fail('maker_checker_required',403)
            if any(e['event_type']=='HUMAN_DECISION' and e['body']['target_event_id']==body.target_event_id for e in events):fail('already_decided')
            if body.decision=='APPROVE':
                if target['event_type']=='OFFER_RECORDED':
                    from .agents.py15_negotiation_strategy.schemas import ConcessionRequest
                    validate_offer(fresh,ConcessionRequest.model_validate(target['body']['amount']))
                elif fresh.assessment.concession_assessment is None or fresh.assessment.concession_assessment.permitted is not True:
                    fail('concession_not_permitted')
                if not rounds or target['body']['round_id']!=rounds[-1]['body']['round_id']:fail('decision_round_not_current')
            extra['target_digest']=target['digest']
            extra['human_decision_only']=True
        view=append_event(session,row,actor,event_type,body,now,extra=extra)
        persist_evaluation(session,assessment,scope,fresh)
        session.flush()
        updated=session.execute(update(PY15NegotiationSession).where(PY15NegotiationSession.id==row.id,
            PY15NegotiationSession.revision==body.expected_revision,PY15NegotiationSession.digest==body.expected_digest)
            .values(revision=view['revision'],digest=view['digest']))
        if updated.rowcount!=1:fail('stale_session_head')
        receipt_and_audit(session,actor,scope,key,event_type,body,view,view['id'],now)
        session.flush()
        authorize_read(session,actor,scope,permission,now,grant_provider)
        check_evidence(session,actor,scope,frozenset(body.evidence_references),now,providers[2])
        if evaluate_runtime(session,actor,scope,current,now,providers,concession=concession,counteroffer=counteroffer).digest!=fresh.digest:
            fail('evidence_changed_during_transaction')
        transaction_authority(session,actor,scope,permission,current,fresh,now,clock,providers,grant_provider,
            historical_refs|frozenset(body.evidence_references))
        session.commit()
        return view
    except Exception:
        session.rollback()
        raise


def validate_offer(audit,amount):
    offer=audit.assessment.offer_range
    if offer.status!='AVAILABLE' or amount.currency!=offer.currency or not offer.minimum<=amount.proposed_amount<=offer.maximum:
        fail('offer_outside_current_policy_or_authority')


def read_assessment_op(session,actor,identifier,now,evidence_provider,grant_provider=None,clock=None):
    row,scope,audit,view=load_assessment(session,identifier)
    authorize_read(session,actor,scope,'assessment.read',now,grant_provider)
    refs=retained_refs(audit)
    checked=checked_time(now,clock)
    authorize_read(session,actor,scope,'assessment.read',checked,grant_provider)
    check_evidence(session,actor,scope,refs,checked,evidence_provider)
    return view


def read_history_op(session,actor,identifier,now,evidence_provider,grant_provider=None,clock=None):
    row=session.get(PY15NegotiationSession,identifier,populate_existing=True)
    if row is None:fail('not_found',404)
    _,scope,audit,_=load_assessment(session,row.assessment_id)
    authorize_read(session,actor,scope,'history.read',now,grant_provider)
    events=history(session,row)
    refs=retained_refs(audit)|frozenset(ref for e in events for ref in e['body'].get('evidence_references',()))
    parent=session.get(PY15Assessment,row.assessment_id)
    for event in events:
        evaluation=load_evaluation(session,event['details']['current_governance_digest'],parent)
        refs=refs|retained_refs(evaluation)
    checked=checked_time(now,clock)
    authorize_read(session,actor,scope,'history.read',checked,grant_provider)
    check_evidence(session,actor,scope,refs,checked,evidence_provider)
    return events


def list_assessments_op(session,actor,dispute_id,now,evidence_provider,grant_provider=None,clock=None):
    rows=session.scalars(select(PY15Assessment).where(PY15Assessment.dispute_id==dispute_id)
        .order_by(PY15Assessment.created_at,PY15Assessment.id).limit(201)).all()
    if len(rows)>200:fail('history_limit',422)
    # No broad dispute grant substitutes for exact member authorization.
    if not rows:fail('not_found',404)
    return [read_assessment_op(session,actor,row.id,now,evidence_provider,grant_provider,clock) for row in rows]


def read_audit_op(session,actor,dispute_id,now,evidence_provider,grant_provider=None,clock=None):
    rows=session.scalars(select(PY15AuditEvent).where(PY15AuditEvent.dispute_id==dispute_id)
        .order_by(PY15AuditEvent.created_at,PY15AuditEvent.id).limit(201)).all()
    if not rows:fail('not_found',404)
    if len(rows)>200:fail('history_limit',422)
    output=[]
    for row in rows:
        assessment=session.scalar(select(PY15Assessment).where(PY15Assessment.dispute_id==dispute_id,
            PY15Assessment.scope_key==row.scope_key).order_by(PY15Assessment.revision.desc()))
        _,scope,audit,_=load_assessment(session,assessment.id)
        authorize_read(session,actor,scope,'audit.read',now,grant_provider)
        check_evidence(session,actor,scope,retained_refs(audit),now,evidence_provider)
        data=restore_snapshot(row.snapshot)
        columns=dict(id=row.id,dispute_id=row.dispute_id,scope_key=row.scope_key,subject=row.subject,
            operation=row.operation,resource_id=row.resource_id,created_at=utc(row.created_at))
        if snapshot_digest(data)!=row.digest or any(data.get(k)!=v for k,v in columns.items()):fail('audit_integrity',503)
        output.append({**data,'digest':row.digest})
        negotiation_event=session.get(PY15NegotiationEvent,row.resource_id)
        if negotiation_event is None:
            negotiation_session=session.get(PY15NegotiationSession,row.resource_id)
            if negotiation_session is not None:
                negotiation_event=session.scalar(select(PY15NegotiationEvent).where(
                    PY15NegotiationEvent.session_id==negotiation_session.id,PY15NegotiationEvent.revision==1))
        if negotiation_event is not None:
            negotiation_session=session.get(PY15NegotiationSession,negotiation_event.session_id)
            if negotiation_session.dispute_id!=scope.dispute_id or negotiation_session.scope_key!=scope_key(scope):
                fail('audit_resource_scope_integrity',503)
            history(session,negotiation_session)
            parent=session.get(PY15Assessment,negotiation_session.assessment_id)
            details=restore_snapshot(negotiation_event.snapshot)['details']
            evaluation=load_evaluation(session,details['current_governance_digest'],parent)
            check_evidence(session,actor,scope,retained_refs(evaluation),now,evidence_provider)
            output[-1]['evaluation_snapshot']=evaluation
        refs=retained_refs(audit)|(retained_refs(evaluation) if negotiation_event is not None else frozenset())
        checked=checked_time(now,clock)
        authorize_read(session,actor,scope,'audit.read',checked,grant_provider)
        check_evidence(session,actor,scope,refs,checked,evidence_provider)
    return output
