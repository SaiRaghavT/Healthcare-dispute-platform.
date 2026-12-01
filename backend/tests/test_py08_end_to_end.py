"""Stage 6 development scenarios: synthetic facts/policy, existing SQLite fixture.

Fixture durations and holiday dates are arithmetic examples, not legal rules.
No PostgreSQL launcher, production provider or environment file is used.
"""
from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import (
    CalendarRegistry, DeadlineRuleRegistry, restore_snapshot, snapshot_digest,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.lifecycle_schemas import DeadlineMilestone
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import DeadlineAssessmentResponse
from app.modules.payer_preidr.py08_api import (
    py08_app, get_py08_clock, get_py08_source_provider, get_py08_policy_provider,
)
from app.modules.payer_preidr.py08_persistence_models import PY08Assessment, PY08AuditEvent, PY08EventSnapshot
from app.modules.payer_preidr.py08_persistence_service import DeadlineRuntimePolicy, DeadlineSourceSnapshot
from test_py07_secure_api import api_db, CASE, headers
from test_py08_protected_api import deadline_api, assess, body, counts, grant, monitor, PREFIX
from test_py08_rule_governance import environment


def install_scenario(*, kind='normal', adjustments=(), holiday=False):
    _, bundle, calendar, context = environment(mode='business_days',
        rule_changes={'adjustment_handling': 'pause_approved_intervals'} if adjustments else None,
        bundle_changes={'state': 'DRAFT'} if kind == 'unapproved' else None,
        calendar_changes={'holidays': (date(2026, 11, 11),)} if holiday else
            {'complete': False} if kind == 'calendar-incomplete' else None)
    if kind == 'unreleased':
        context = replace(context, released_bundle_digests=frozenset())
    if kind == 'no-source-evidence':
        context = replace(context, source_evidence=())
    def policy(scope, now):
        return DeadlineRuntimePolicy(replace(context, evaluation_at=now),
            DeadlineRuleRegistry(bundles=() if kind == 'inactive' else (bundle,)),
            CalendarRegistry(calendars=(calendar,)),
            (DeadlineMilestone(milestone_id='synthetic-submission', rule_id=bundle.rules[0].rule.rule_id,
                completion_event_type='idr_submission_date'),))
    def sources(session, scope, now):
        def event(identifier, event_type, day):
            return dict(record_id=identifier, scope=scope, event_type=event_type, event_date=day,
                source_system='synthetic-stage6', source_reference=f'synthetic/{identifier}',
                evidence_references=[f'synthetic-proof/{identifier}'])
        start = date(2026, 11, 11) if scope.negotiation_cycle_id == 'second-cycle' else date(2026, 11, 10)
        records = [] if kind == 'missing' else [event('negotiation-start', 'open_negotiation_start_date', start)]
        if kind == 'conflict':
            records.append(event('conflicting-start', 'open_negotiation_start_date', date(2026, 11, 11)))
        if kind == 'chronology':
            records.append(event('impossible-end', 'open_negotiation_end_date', date(2026, 11, 9)))
        if kind in {'completed', 'late'}:
            records.append(event('actual-submission', 'idr_submission_date',
                date(2026, 11, 12) if kind == 'completed' else date(2026, 11, 14)))
        return DeadlineSourceSnapshot(scope=scope, negotiation_events=records,
            coverage=[dict(source=source, status='available', complete=True, covered_through=now,
                source_reference=f'synthetic/{source}/snapshot', evidence_references=[f'synthetic/{source}/attestation'])
                for source in ('negotiation', 'payment')],
            adjustments=[dict(scope=scope, adjustment=item) for item in adjustments],
            jurisdiction_context={'state': 'CA'}, plan_context={'market': 'synthetic-plan'})
    py08_app.dependency_overrides[get_py08_source_provider] = lambda: sources
    py08_app.dependency_overrides[get_py08_policy_provider] = lambda: policy


def clock(instant):
    py08_app.dependency_overrides[get_py08_clock] = lambda: lambda: datetime.fromisoformat(instant)


@pytest.mark.parametrize('kind,expected', [
    ('normal', 'UPCOMING'), ('missing', 'UNKNOWN'), ('conflict', 'CONFLICT'),
    ('chronology', 'CONFLICT'), ('completed', 'COMPLETED'), ('late', 'COMPLETED'),
    ('missed', 'OVERDUE'), ('unapproved', 'UNKNOWN'), ('unreleased', 'UNKNOWN'),
    ('no-source-evidence', 'UNKNOWN'), ('calendar-incomplete', 'UNKNOWN'), ('inactive', 'UNKNOWN'),
])
def test_scoped_ingestion_to_api_monitor_and_immutable_audit(deadline_api, kind, expected):
    client, engine = deadline_api
    install_scenario(kind=kind)
    clock('2026-11-15T12:00:00+00:00' if kind in {'completed', 'late', 'missed'} else '2026-11-12T12:00:00+00:00')
    result = assess(client, data=body(correlation_id='stage6-synthetic'))
    assert result.status_code == 201, result.text
    view = result.json()
    item = monitor(client).json()[0]
    assert item['status'] == expected
    assert view['assessment']['correlation_id'] == 'stage6-synthetic'
    assert view['scope']['negotiation_cycle_id'] == 'synthetic-cycle'
    if expected in {'UNKNOWN', 'CONFLICT'}:
        assert view['assessment']['overall_assessment_status'] in {'UNKNOWN', 'CONFLICT'}
        assert view['assessment']['human_review_required']
        assert all(row['calculated_due_date'] is None for row in view['assessment']['deadline_results'])
    if kind in {'late', 'missed'}:
        assert item['lifecycle_status'] == 'MISSED' and item['human_review_required']
    if kind == 'completed':
        assert item['lifecycle_status'] == 'MET' and item['completed_date'] == '2026-11-12'
    before = counts(engine)
    assert client.get(f"{PREFIX}/assessments/{view['assessment_id']}", headers=headers()).json() == view
    assert monitor(client).json()[0] == item
    assert counts(engine) == before
    with Session(engine) as session:
        stored = session.get(PY08Assessment, UUID(view['assessment_id']))
        audit = session.scalar(select(PY08AuditEvent).where(PY08AuditEvent.assessment_id == stored.id))
        events = session.get(PY08EventSnapshot, stored.id)
        assert stored.assessment_digest == view['digest']
        assert audit.payload_digest == snapshot_digest(restore_snapshot(audit.payload_snapshot))
        assert 'stage6-synthetic' in events.preparation_snapshot
        if kind != 'missing':
            assert 'synthetic-proof/negotiation-start' in events.preparation_snapshot
        with pytest.raises(DBAPIError, match='PY08 immutable record'):
            session.execute(update(PY08AuditEvent).where(PY08AuditEvent.id == audit.id).values(operation='tampered'))
        session.rollback()


def test_monitor_projection_then_evidenced_reassessments_preserve_history(deadline_api):
    client, engine = deadline_api
    install_scenario()
    first = assess(client).json()
    before = counts(engine)
    # The stored lifecycle is not changed by the clock crossing a deadline.
    clock('2026-11-14T07:30:00+00:00')
    assert monitor(client).json()[0]['status'] == 'DUE'  # Still Nov 13 in governing zone.
    clock('2026-11-14T08:30:00+00:00')
    projected = monitor(client).json()[0]
    assert projected['status'] == 'OVERDUE' and projected['lifecycle_status'] == 'PENDING'
    assert projected['requires_refresh'] and counts(engine) == before
    missed = assess(client, key='fresh-complete-source', data=body(expected_head_digest=first['digest']))
    assert missed.status_code == 201, missed.text
    assert monitor(client).json()[0]['lifecycle_status'] == 'MISSED'
    install_scenario(kind='completed')
    completed = assess(client, key='actual-completion', data=body(expected_head_digest=missed.json()['digest']))
    assert completed.status_code == 201, completed.text
    assert completed.json()['revision'] == 3
    assert monitor(client).json()[0]['status'] == 'COMPLETED'
    assert monitor(client).json()[0]['lifecycle_status'] == 'MET'
    assert client.get(f"{PREFIX}/assessments/{first['assessment_id']}", headers=headers()).json() == first
    assert counts(engine) == (3, 3, 3, 1, 3, 3)


def test_separate_cycle_heads_cannot_merge_events_or_adjustments(deadline_api):
    client, engine = deadline_api
    grant(engine, cycle='second-cycle')
    install_scenario()
    clock('2026-11-12T12:00:00+00:00')
    first = assess(client).json()
    second = assess(client, key='second', data={**body(), 'negotiation_cycle_id': 'second-cycle'})
    assert second.status_code == 201, second.text
    second = second.json()
    assert first['revision'] == second['revision'] == 1
    assert first['assessment']['deadline_results'][0]['calculated_due_date'] == '2026-11-13'
    assert second['assessment']['deadline_results'][0]['calculated_due_date'] == '2026-11-16'
    assert monitor(client).json()[0]['assessment_id'] == first['assessment_id']
    assert monitor(client, negotiation_cycle_id='second-cycle').json()[0]['assessment_id'] == second['assessment_id']
    assert counts(engine) == (2, 2, 2, 2, 2, 2)


@pytest.mark.parametrize('reverse', [False, True])
def test_adjustment_union_duplicate_and_holiday_boundary_through_api(deadline_api, reverse):
    from test_py08_safety_remediation import pause
    client, engine = deadline_api
    first = pause('synthetic-pause-a', '2026-11-12', '2026-11-12')
    second = pause('synthetic-pause-b', '2026-11-12', '2026-11-13')
    future = pause('synthetic-future', '2026-12-08', '2026-12-09')
    adjustments = [first, second, first, future]
    install_scenario(adjustments=list(reversed(adjustments)) if reverse else adjustments, holiday=True)
    clock('2026-11-12T12:00:00+00:00')
    result = assess(client)
    assert result.status_code == 201, result.text
    view = result.json()
    assert view['assessment']['deadline_results'][0]['calculated_due_date'] == '2026-11-18'
    assert monitor(client).json()[0]['calendar_versions'] == [{'calendar_id': 'synthetic-calendar', 'version': 'v1'}]
    with Session(engine) as session:
        row = session.get(PY08EventSnapshot, UUID(view['assessment_id']))
        assert all(identifier in row.preparation_snapshot for identifier in ('synthetic-pause-a', 'synthetic-pause-b', 'synthetic-future'))


@pytest.mark.parametrize('kind', ['normal', 'missing', 'conflict', 'missed'])
def test_persisted_response_uses_existing_orchestrator_and_downstream_contracts(deadline_api, monkeypatch, kind):
    from app.modules.payer_preidr.graph import orchestrator
    from test_payer_preidr_orchestrator import request
    client, _ = deadline_api
    install_scenario(kind=kind)
    clock('2026-11-15T12:00:00+00:00' if kind == 'missed' else '2026-11-12T12:00:00+00:00')
    response = assess(client, data=body(correlation_id='stage6-routing'))
    assert response.status_code == 201, response.text
    deadline = DeadlineAssessmentResponse.model_validate(response.json()['assessment'])
    original = deadline.model_dump(mode='json')
    # Explicit compatibility adapter only: production orchestration still uses
    # its existing run_py08 interface and does not implicitly load persistence.
    monkeypatch.setattr(orchestrator, 'run_py08', lambda payload, config=None: deadline)
    payload = request()
    payload.update(dispute_id=str(CASE), correlation_id='stage6-routing')
    for name in ('py07_input', 'py08_input', 'py11_input', 'py12_input', 'py13_context', 'py15_context', 'py16_context'):
        payload[name].update(dispute_id=str(CASE), correlation_id='stage6-routing')
    received = {}
    for name, field in (('py13', 'py08_deadline_context'), ('py15', 'py08_deadline_context'), ('py16', 'py08_deadline_result')):
        actual = getattr(orchestrator, f'run_{name}')
        def capture(value, config=None, *, name=name, field=field, actual=actual):
            received[name] = getattr(value, field).model_dump(mode='json')
            return actual(value, config)
        monkeypatch.setattr(orchestrator, f'run_{name}', capture)
    result = orchestrator.run_payer_orchestrator(payload)
    assert not result.agent_errors
    assert result.py07_result.dispute_id == str(CASE)
    assert result.py08_result.model_dump(mode='json') == original
    assert received == {name: original for name in ('py13', 'py15', 'py16')}
    assert result.human_review_required
    assert result.is_submission_authorization is False and result.is_legal_determination is False
