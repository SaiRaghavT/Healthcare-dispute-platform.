"""Synthetic in-memory canonical and upstream fixtures; no database writes."""
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from uuid import UUID, uuid4
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py11_batching import run_py11, run_scoped_py11
from app.modules.payer_preidr.agents.py11_batching.canonical_adapter import read_canonical_records
from app.modules.payer_preidr.agents.py11_batching.integration_schemas import (
    CanonicalBatchRecords, CanonicalBatchScope, PY07BatchContext, PY08BatchContext,
    TrustedBatchContext, UpstreamPin,
)
from app.modules.payer_preidr.agents.py11_batching.upstream_adapter import upstream_evidence
from app.modules.payer_preidr.agents.py07_eligibility_pathway.governance_schemas import snapshot_digest, restore_snapshot
from app.modules.payer_preidr.py07_api_schemas import AssessmentResponse
from app.modules.payer_preidr.py08_api_schemas import DeadlineAssessmentView
from app.modules.payer_preidr.py07_canonical_models import CanonicalDispute, CanonicalClaim, CanonicalLine
from app.modules.payer_preidr.agents.py08_deadline_compliance import prepare_deadline_events, evaluate_deadline_lifecycle, run_governed_py08
from app.modules.payer_preidr.agents.py08_deadline_compliance.lifecycle_schemas import DeadlineEventScope, DeadlineMilestone
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import DeadlineRuleRegistry, CalendarRegistry
from test_py08_rule_governance import environment, NOW
from test_py11_batching import item, request, rule, config

D, C, L1, L2 = (UUID(f'00000000-0000-0000-0000-{n:012d}') for n in (1101,1102,1103,1104))
NUMBER = '000-SYNTHETIC-CLAIM'


def eligibility(line):
    identifier = uuid4()
    scope = dict(dispute_id=str(D), claim_number=NUMBER, line_item_id=str(line))
    evidence = f'synthetic-py07-proof/{line}'
    return PY07BatchContext(contract_version='py07-assessment-v1',source_reference=f'synthetic-py07/{line}', assessment=AssessmentResponse(
        assessment_id=identifier, dispute_id=D, dispute_claim_id=C, line_item_id=line,
        assessment_digest='f'*64, created_at=NOW, valid_until=NOW+timedelta(hours=1), ruleset_version='synthetic-py07-v1',
        eligibility=dict(dispute_id=str(D), assessment_id=identifier, correlation_id='synthetic-py07',
            assessment_status='PASS', potential_federal_idr_eligibility=True, human_review_required=False,
            evidence_references=[evidence], ruleset_version='synthetic-py07-v1', assessment_timestamp=NOW),
        candidate_pathways=dict(scope=scope, config_version='synthetic-pathways-v1', status='UNKNOWN', explanation_codes=['synthetic-candidate-only'],
            candidates=[dict(pathway='UNDETERMINED', status='UNKNOWN', scope=scope, explanation_codes=['synthetic-candidate-only'],
                explanation='Artificial candidate fixture, never legal approval.', evidence_references=[evidence])]),
        preparation=dict(facts=[], completeness=dict(profile_id='synthetic',profile_version='v1',status='complete'),
            ready_for_assessment=True, human_review_required=False)))


def deadline(line):
    scope = DeadlineEventScope(dispute_id=D, claim_id=C, claim_number=NUMBER, line_id=line, negotiation_cycle_id='synthetic-cycle')
    dispute = CanonicalDispute(dispute_id=D, organization_id=uuid4(), organization_type='PAYER', workflow_side='PAYER')
    claim = CanonicalClaim(dispute_claim_id=C, dispute_id=D, claim_number=NUMBER)
    selected = CanonicalLine(line_item_id=line, dispute_claim_id=C, dispute_id=D, line_number=1, service_date=date(2026,11,9))
    prepared = prepare_deadline_events(scope, dispute=dispute, claim=claim, line=selected,
        negotiation_events=[dict(record_id='synthetic-start',scope=scope,event_type='open_negotiation_start_date',event_date=date(2026,11,10),
            source_system='synthetic',source_reference='synthetic-event',evidence_references=['synthetic-event-proof'])],
        source_coverage=[dict(source=source,status='available',complete=True,covered_through=NOW,
            source_reference='synthetic-coverage',evidence_references=['synthetic-coverage-proof']) for source in ('negotiation','payment')],
        assessment_timestamp=NOW,correlation_id='synthetic-py08')
    cycle = prepared.cycles[0]
    cycle.request.plan_context = {'market':'synthetic-plan'}
    cycle.request.jurisdiction_context = {'state':'CA'}
    _, bundle, calendar, context = environment(mode='business_days')
    governed = run_governed_py08(cycle.request,context=context,registry=DeadlineRuleRegistry(bundles=(bundle,)),calendars=CalendarRegistry(calendars=(calendar,)))
    life = evaluate_deadline_lifecycle(cycle,governed,[DeadlineMilestone(milestone_id='synthetic-submit',rule_id='TEST-DEADLINE',completion_event_type='idr_submission_date')])
    data = dict(assessment_id=governed.assessment.assessment_id,dispute_id=D,scope=scope,revision=1,created_at=NOW,
        governing_timezone=governed.audit.governing_timezone,assessment=governed.assessment,preparation_status=prepared.status,
        lifecycle=life,governance_digest=snapshot_digest(governed.audit),preparation_digest=snapshot_digest(prepared))
    view = DeadlineAssessmentView(**data,digest=snapshot_digest(data))
    return PY08BatchContext(contract_version='py08-assessment-v1',source_reference=f'synthetic-py08/{line}',assessment=view)


def pin(source, value):
    payload=value.assessment
    return UpstreamPin(source=source,contract_version=value.contract_version,claim_id=C,
        line_id=payload.line_item_id if source=='PY-07' else payload.scope.line_id,
        negotiation_cycle_id=None if source=='PY-07' else 'synthetic-cycle',assessment_id=payload.assessment_id,
        payload_digest=snapshot_digest(value),ruleset_version=payload.ruleset_version if source=='PY-07' else payload.assessment.ruleset_version,
        pathway_version=payload.candidate_pathways.config_version if source=='PY-07' else None,
        valid_until=NOW+timedelta(hours=1),verified_evidence_references=upstream_evidence(value))


@pytest.fixture
def scenario():
    records=CanonicalBatchRecords(disputes=(dict(dispute_id=D,workflow_side='PAYER',organization_type='PAYER'),),
        claims=(dict(dispute_claim_id=C,dispute_id=D,claim_number=NUMBER),),
        lines=tuple(dict(line_item_id=line,dispute_claim_id=C,dispute_id=D,service_date=date(2026,11,9),service_code='CPT-A',service_code_system='synthetic-code-system') for line in (L1,L2)))
    scope=CanonicalBatchScope(dispute_id=D,lines=tuple(dict(claim_id=C,line_id=line,negotiation_cycle_id='synthetic-cycle') for line in (L1,L2)))
    py07=tuple(eligibility(line) for line in (L1,L2))
    py08=tuple(deadline(line) for line in (L1,L2))
    context=TrustedBatchContext(scope=scope,evaluation_at=NOW,pins=tuple(pin(s,value) for s,values in (('PY-07',py07),('PY-08',py08)) for value in values))
    payload=request([item(str(line),claim_ref=NUMBER,service_date='2026-11-09') for line in (L1,L2)],dispute_id=str(D))
    return dict(payload=payload,records=records,context=context,py07=py07,py08=py08,config=config(rule()))


def run(scenario, **changes):
    data={**scenario,**changes}
    payload=data.pop('payload')
    return run_scoped_py11(payload,**data)


def blocked(result):
    assert result.assessment.overall_status.value in {'UNKNOWN','CONFLICT','FAIL'}
    assert not result.assessment.proposed_groups
    assert result.assessment.human_review_required


def require(scenario, source='PY-08', **changes):
    settings=deepcopy(scenario['config'])
    settings['rules'][0]['upstream_requirements']=[dict(source=source,allowed_statuses=['ON_TRACK'] if source=='PY-08' else ['PASS'],**changes)]
    return settings


def repin(scenario, py07=None, py08=None):
    values07=scenario['py07'] if py07 is None else py07
    values08=scenario['py08'] if py08 is None else py08
    return scenario['context'].model_copy(update={'pins':tuple(pin(s,v) for s,values in (('PY-07',values07),('PY-08',values08)) for v in values)})


def test_valid_mapping_retains_typed_context_and_existing_response(scenario):
    original=deepcopy(scenario['payload'])
    result=run(scenario)
    assert result.assessment.proposed_groups[0].included_line_item_ids==[str(L1),str(L2)]
    assert result.assessment.overall_status=='NEEDS_REVIEW'  # Candidate pathways remain advisory UNKNOWN.
    assert result.status=='UNKNOWN'
    assert scenario['payload']==original
    assert 'synthetic-code-system' in result.canonical_snapshot
    assert 'synthetic-py07-v1' in result.upstream_snapshot and 'synthetic-calendar' in result.upstream_snapshot
    assert result.assessment.is_submission_authorization is False
    copy=result.assessment; copy.proposed_groups.clear()
    assert result.assessment.proposed_groups


@pytest.mark.parametrize('record,field', [('disputes','dispute_id'),('claims','dispute_id'),('lines','dispute_id'),('lines','dispute_claim_id')])
def test_cross_dispute_and_claim_ownership_is_rejected(scenario,record,field):
    records=scenario['records'].model_dump(mode='python')
    records[record][0][field]=uuid4()
    blocked(run(scenario,records=records))


@pytest.mark.parametrize('record', ['disputes','claims','lines'])
@pytest.mark.parametrize('conflicting', [False,True])
def test_duplicated_or_contradictory_canonical_rows(scenario,record,conflicting):
    records=scenario['records'].model_dump(mode='python')
    duplicate=deepcopy(records[record][0])
    if conflicting:
        field={'disputes':'workflow_side','claims':'claim_number','lines':'service_code'}[record]
        duplicate[field]='CONTRADICTORY'
    records[record]=(*records[record],duplicate)
    result=run(scenario,records=records)
    blocked(result)
    assert any(f.code=='conflicting_canonical_record' if conflicting else f.code=='duplicate_canonical_record' for f in result.findings)


@pytest.mark.parametrize('record', ['disputes','claims','lines'])
def test_unavailable_canonical_records_do_not_borrow_caller_labels(scenario,record):
    records=scenario['records'].model_dump(mode='python'); records[record]=()
    blocked(run(scenario,records=records))


@pytest.mark.parametrize('field,value', [('claim_reference','OTHER'),('service_code','OTHER'),('service_date','2026-11-08')])
def test_caller_facts_cannot_override_canonical_facts(scenario,field,value):
    payload=deepcopy(scenario['payload']); payload['line_items'][0][field]['value']=value
    blocked(run(scenario,payload=payload))


def test_missing_caller_facts_are_mapped_without_inventing_encounter_or_provider(scenario):
    payload=deepcopy(scenario['payload'])
    for row in payload['line_items']:
        for field in ('claim_reference','service_code','service_date'):
            row.pop(field)
    result=run(scenario,payload=payload)
    assert result.assessment.proposed_groups
    mapped=restore_snapshot(result.canonical_snapshot)['prepared']['line_items'][0]
    assert mapped['claim_reference']['value']==NUMBER
    assert mapped['service_code']['source_reference'].startswith('public.dispute_line_item/')
    assert mapped['encounter_id']['source_reference'] is None


@pytest.mark.parametrize('source', ['PY-07','PY-08'])
@pytest.mark.parametrize('problem', ['missing','stale','version','digest','evidence','duplicate','foreign-claim','assessment'])
def test_advisory_errors_keep_proposals_but_required_errors_block(scenario,source,problem):
    pins=list(scenario['context'].pins)
    position=next(i for i,p in enumerate(pins) if p.source==source)
    pin0=pins[position]
    updates={'stale':{'valid_until':NOW},'version':{'ruleset_version':'unreleased'},'digest':{'payload_digest':'0'*64},
        'evidence':{'verified_evidence_references':frozenset()},'foreign-claim':{'claim_id':uuid4()},'assessment':{'assessment_id':uuid4()}}
    if problem=='missing':
        pins.pop(position)
    elif problem=='duplicate':
        pins.append(pin0)
    else:
        pins[position]=pin0.model_copy(update=updates[problem])
    context=scenario['context'].model_copy(update={'pins':tuple(pins)})
    result=run(scenario,context=context)
    assert result.assessment.proposed_groups and result.assessment.human_review_required
    assert result.assessment.overall_status=='NEEDS_REVIEW'
    blocked(run(scenario,context=context,config=require(scenario,source)))


@pytest.mark.parametrize('source', ['PY-07','PY-08'])
def test_valid_required_upstream_evidence_can_group(scenario,source):
    result=run(scenario,config=require(scenario,source))
    assert result.assessment.proposed_groups
    assert result.assessment.human_review_required  # Pathways and pending milestones are not approvals.


def test_legacy_rule_requiring_upstream_cannot_use_opaque_request_context(scenario):
    payload=deepcopy(scenario['payload'])
    payload['py07_context']={'status':'PASS','verified':True}
    result=run_py11(payload,require(scenario,'PY-07'))
    assert result.overall_status=='UNKNOWN' and not result.proposed_groups


def test_pathway_and_lifecycle_gates_must_be_explicit(scenario):
    assert run(scenario,config=require(scenario,'PY-07')).assessment.proposed_groups
    blocked(run(scenario,config=require(scenario,'PY-07',require_pathway=True)))
    assert run(scenario,config=require(scenario,'PY-08',allowed_lifecycle_statuses=['PENDING'])).assessment.proposed_groups
    blocked(run(scenario,config=require(scenario,'PY-08',allowed_lifecycle_statuses=['MET'])))


@pytest.mark.parametrize('source', ['PY-07','PY-08'])
def test_unknown_and_conflicting_assessments_are_not_positive_gates(scenario,source):
    for status in ('UNKNOWN','CONFLICT'):
        values=deepcopy(scenario['py07' if source=='PY-07' else 'py08'])
        if source=='PY-07':
            values[0].assessment.eligibility.assessment_status=type(values[0].assessment.eligibility.assessment_status)(status)
            values[0].assessment.eligibility.potential_federal_idr_eligibility=None
            context=repin(scenario,py07=values)
        else:
            view=values[0].assessment
            view.assessment.overall_assessment_status=type(view.assessment.overall_assessment_status)(status)
            view.digest=snapshot_digest(view.model_dump(mode='python',exclude={'digest'}))
            context=repin(scenario,py08=values)
        changes={'py07' if source=='PY-07' else 'py08':values,'context':context}
        assert run(scenario,**changes).assessment.proposed_groups
        blocked(run(scenario,config=require(scenario,source),**changes))


def test_py07_nested_assessment_scope_version_and_expiry_are_checked(scenario):
    for field,value in [('assessment_id',uuid4()),('dispute_id',str(uuid4())),('ruleset_version','different')]:
        values=deepcopy(scenario['py07']); setattr(values[0].assessment.eligibility,field,value)
        result=run(scenario,py07=values,context=repin(scenario,py07=values),config=require(scenario,'PY-07'))
        blocked(result)
    values=deepcopy(scenario['py07']); values[0].assessment.valid_until=NOW
    blocked(run(scenario,py07=values,context=repin(scenario,py07=values),config=require(scenario,'PY-07')))


def test_py08_negotiation_cycle_and_lifecycle_lineage_are_checked(scenario):
    values=deepcopy(scenario['py08']); view=values[0].assessment
    view.scope.negotiation_cycle_id='other-cycle'; view.lifecycle.negotiation_cycle_id='other-cycle'
    view.digest=snapshot_digest(view.model_dump(mode='python',exclude={'digest'}))
    blocked(run(scenario,py08=values,context=repin(scenario,py08=values),config=require(scenario)))
    values=deepcopy(scenario['py08']); view=values[0].assessment
    view.lifecycle.results[0].rule_version='other-version'
    view.digest=snapshot_digest(view.model_dump(mode='python',exclude={'digest'}))
    blocked(run(scenario,py08=values,context=repin(scenario,py08=values),config=require(scenario)))


def test_read_adapter_only_selects_columns_and_never_flushes_or_controls_transaction(scenario):
    records=scenario['records']
    data=[records.disputes,records.claims,records.lines]
    session=Mock(new=set(),dirty=set(),deleted=set(),no_autoflush=nullcontext())
    session.execute.side_effect=[Mock(mappings=lambda rows=rows:Mock(all=lambda:[row.model_dump(mode='python') for row in rows])) for rows in data]
    actual=read_canonical_records(session,scenario['context'].scope)
    assert actual==records
    assert len(session.execute.call_args_list)==3
    assert all(call.args[0].is_select and call.args[0]._for_update_arg is None for call in session.execute.call_args_list)
    for name in ('flush','commit','rollback','close','add','delete'):
        getattr(session,name).assert_not_called()


def test_pending_writes_and_unavailable_reader_fail_closed_without_mutating_session(scenario):
    session=Mock(new={'pending'},dirty=set(),deleted=set())
    result=run(scenario,records=None,session=session)
    blocked(result); session.execute.assert_not_called(); session.flush.assert_not_called()
    session=Mock(new=set(),dirty=set(),deleted=set(),no_autoflush=nullcontext())
    session.execute.side_effect=RuntimeError('private-database-detail')
    result=run(scenario,records=None,session=session)
    blocked(result)
    assert 'private-database-detail' not in result.assessment.model_dump_json()


def test_trusted_clock_and_canonical_selection_must_be_explicit(scenario):
    context=scenario['context'].model_copy(update={'evaluation_at':NOW+timedelta(seconds=1)})
    blocked(run(scenario,context=context))
    blocked(run(scenario,records=None))
    scope=scenario['context'].scope
    duplicate=scope.model_copy(update={'lines':(scope.lines[0],scope.lines[0])})
    blocked(run(scenario,context=scenario['context'].model_copy(update={'scope':duplicate})))


def test_retained_companion_snapshots_detect_tampering(scenario):
    result=run(scenario)
    data=result.model_dump(mode='python'); data['canonical_digest']='0'*64
    with pytest.raises(ValidationError):
        type(result).model_validate(data)


@pytest.mark.parametrize('source', ['PY-07','PY-08'])
def test_missing_and_duplicate_context_is_advisory_until_required(scenario,source):
    key='py07' if source=='PY-07' else 'py08'
    for values in ((),(*scenario[key],scenario[key][0])):
        assert run(scenario,**{key:values}).assessment.proposed_groups
        blocked(run(scenario,config=require(scenario,source),**{key:values}))


@pytest.mark.parametrize('source', ['PY-07','PY-08'])
@pytest.mark.parametrize('problem', ['naive-time','future-time','unsupported-contract'])
def test_unavailable_time_or_contract_does_not_destroy_advisory_proposals(scenario,source,problem):
    key='py07' if source=='PY-07' else 'py08'
    values=deepcopy(scenario[key])
    if problem=='unsupported-contract':
        values=(values[0].model_copy(update={'contract_version':'unsupported'}),*values[1:])
    else:
        payload=values[0].assessment
        payload.created_at=NOW.replace(tzinfo=None) if problem=='naive-time' else NOW+timedelta(seconds=1)
        if source=='PY-08':
            payload.digest=snapshot_digest(payload.model_dump(mode='python',exclude={'digest'}))
    context=repin(scenario,**{key:values}) if problem!='unsupported-contract' else scenario['context']
    assert run(scenario,context=context,**{key:values}).assessment.proposed_groups
    blocked(run(scenario,context=context,config=require(scenario,source),**{key:values}))


def test_evidence_is_verified_for_the_exact_source_line_binding(scenario):
    pins=list(scenario['context'].pins)
    pins[0]=pins[0].model_copy(update={'verified_evidence_references':pins[1].verified_evidence_references})
    context=scenario['context'].model_copy(update={'pins':tuple(pins)})
    blocked(run(scenario,context=context,config=require(scenario,'PY-07')))


def test_known_disallowed_upstream_status_is_policy_failure_not_unknown(scenario):
    values=deepcopy(scenario['py07'])
    result=values[0].assessment.eligibility
    result.assessment_status=type(result.assessment_status)('FAIL')
    result.potential_federal_idr_eligibility=False
    context=repin(scenario,py07=values)
    assert run(scenario,py07=values,context=context).assessment.proposed_groups
    gated=run(scenario,py07=values,context=context,config=require(scenario,'PY-07'))
    blocked(gated)
    assert gated.assessment.overall_status=='FAIL'


def test_contradictory_eligibility_summary_and_review_requirements_fail_closed(scenario):
    values=deepcopy(scenario['py07']); values[0].assessment.eligibility.potential_federal_idr_eligibility=False
    blocked(run(scenario,py07=values,context=repin(scenario,py07=values),config=require(scenario,'PY-07')))
    blocked(run(scenario,config=require(scenario,'PY-08',require_no_human_review=True)))


def test_payload_size_limits_include_upstream_contexts(scenario):
    from app.modules.payer_preidr.agents.py11_batching.schemas import MAX_REQUEST_BYTES
    values=deepcopy(scenario['py07'])
    values[0].assessment.preparation.completeness.profile_version='x'*(MAX_REQUEST_BYTES+1)
    assert run(scenario,py07=values).assessment.proposed_groups
    blocked(run(scenario,py07=values,config=require(scenario,'PY-07')))


def test_unresolved_advisory_context_never_changes_group_membership(scenario):
    baseline=run_py11(scenario['payload'],scenario['config'])
    scoped=run(scenario,py07=(),py08=()).assessment
    assert [g.group_id for g in baseline.proposed_groups]==[g.group_id for g in scoped.proposed_groups]
    assert scoped.overall_status=='NEEDS_REVIEW' and scoped.human_review_required


def test_deterministic_context_order_and_read_only_source_provenance(scenario):
    first=run(scenario)
    second=run(scenario,py07=tuple(reversed(scenario['py07'])),py08=tuple(reversed(scenario['py08'])))
    assert first.assessment==second.assessment
    assert first.upstream_digest==second.upstream_digest


@pytest.mark.parametrize('source', ['PY-07','PY-08'])
def test_contract_versions_must_be_explicit(scenario,source):
    key='py07' if source=='PY-07' else 'py08'
    values=[value.model_dump(mode='python') for value in scenario[key]]
    values[0].pop('contract_version')
    assert run(scenario,**{key:values}).assessment.proposed_groups
    blocked(run(scenario,config=require(scenario,source),**{key:values}))


def test_canonical_date_only_and_bad_scope_records_are_not_disclosed(scenario):
    records=scenario['records'].model_dump(mode='python')
    records['lines'][0]['service_date']=NOW
    blocked(run(scenario,records=records))
    records=scenario['records'].model_dump(mode='python')
    records['lines'][0]['dispute_id']=uuid4()
    records['lines'][0]['service_code']='private-foreign-dispute-value'
    result=run(scenario,records=records)
    blocked(result)
    assert 'private-foreign-dispute-value' not in result.canonical_snapshot


def test_canonical_snapshot_failure_never_falls_back_to_legacy_unscoped_execution(scenario):
    records=scenario['records'].model_copy(update={'lines':()})
    assert run_py11(scenario['payload'],scenario['config']).proposed_groups
    blocked(run(scenario,records=records,py07=(),py08=()))


def test_scoped_response_remains_compatible_with_existing_orchestrator(monkeypatch,scenario):
    from app.modules.payer_preidr.graph import orchestrator
    from test_payer_preidr_orchestrator import request as orchestrator_request
    scoped=run(scenario)
    monkeypatch.setattr(orchestrator,'run_py11',lambda payload,config=None:scoped.assessment)
    payload=orchestrator_request()
    payload.update(dispute_id=str(D),correlation_id='corr-11')
    for name in ('py07_input','py08_input','py11_input','py12_input','py13_context','py15_context','py16_context'):
        payload[name].update(dispute_id=str(D),correlation_id='corr-11')
    result=orchestrator.run_payer_orchestrator(payload)
    assert not result.agent_errors
    assert result.py11_result==scoped.assessment
    assert result.py13_result and result.py15_result and result.py16_result
    assert result.human_review_required and not result.is_submission_authorization


def test_trusted_assessment_day_cannot_be_shifted_by_caller_offset(scenario):
    from datetime import timezone
    payload=deepcopy(scenario['payload'])
    payload['assessment_timestamp']=NOW.astimezone(timezone(timedelta(hours=14))).isoformat()
    blocked(run(scenario,payload=payload))
    settings=deepcopy(scenario['config']); settings['governing_timezone']='America/Los_Angeles'
    assert run(scenario,payload=payload,config=settings).assessment.proposed_groups


def test_required_upstream_does_not_hide_existing_grouping_conflicts_or_unknowns(scenario):
    payload=deepcopy(scenario['payload'])
    payload['line_items'][0]['encounter_id']={'availability':'conflict','value':None}
    result=run(scenario,payload=payload,py07=(),config=require(scenario,'PY-07'))
    assert result.assessment.overall_status=='CONFLICT'
    payload['line_items'][0]['encounter_id']={'availability':'missing','value':None}
    values=deepcopy(scenario['py07'])
    eligibility=values[0].assessment.eligibility
    eligibility.assessment_status=type(eligibility.assessment_status)('FAIL')
    eligibility.potential_federal_idr_eligibility=False
    result=run(scenario,payload=payload,py07=values,context=repin(scenario,py07=values),config=require(scenario,'PY-07'))
    assert result.assessment.overall_status=='UNKNOWN'
