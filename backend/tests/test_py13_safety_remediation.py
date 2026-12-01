"""Synthetic regression cases for the six Stage 1 triage safety findings."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from test_py13_dispute_triage import base, policy, py08
from app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from app.modules.payer_preidr.agents.py13_dispute_triage.rules import select_rule
from app.modules.payer_preidr.agents.py13_dispute_triage.schemas import (
    Dimension, PY13Config, TriageAssessmentRequest,
)

IDENTITY = dict(assessment_id='11111111-1111-1111-1111-111111111113',
                correlation_id='synthetic-triage-stage2',
                assessment_timestamp='2026-11-11T00:30:00+00:00')


def request(**changes):
    return base(**{**IDENTITY, **changes})


def dimension(result, name):
    return next(item for item in result.dimensions if item.dimension == name)


def production_config():
    # Synthetic metadata tests validation only, never an approved platform release.
    return PY13Config.model_validate(policy(fixture_only=False, owner='synthetic-owner',
        approver='synthetic-checker', source_pinpoint='Synthetic test section',
        source_reference='https://example.invalid/synthetic-triage'))


def test_overlapping_rules_fail_closed_in_both_orders():
    config = policy()
    second = deepcopy(config['rules'][0])
    second.update(rule_id='second', rule_version='second-version')
    for scores in second['category_scores'].values():
        for key in scores:
            scores[key] = 100
    results = [run_py13(request(), {**config, 'rules': rules}) for rules in (
        [config['rules'][0], second], [second, config['rules'][0]])]
    assert results[0].model_dump() == results[1].model_dump()
    for result in results:
        assert result.priority_status in {'UNKNOWN', 'CONFLICT'}
        assert result.priority is result.overall_score is result.selected_rule_id is None
        assert result.human_review_required
        assert 'ambiguous_active_triage_rules' in result.human_review_reasons
        assert len(result.dimensions) == 9


def test_rule_selector_rejects_ambiguity_without_inventing_precedence():
    config = policy()
    other = {**deepcopy(config['rules'][0]), 'rule_id': 'other'}
    config['rules'].append(other)
    with pytest.raises(ValueError, match='ambiguous'):
        select_rule(PY13Config.model_validate(config), datetime(2026, 11, 11).date())


@pytest.mark.parametrize('field,value', [
    ('owner', None), ('owner', '   '), ('approver', None), ('source_pinpoint', None),
    ('source_reference', ''), ('effective_from', None),
    ('weights', {Dimension.DEADLINE_URGENCY: Decimal('NaN')}),
    ('category_scores', {Dimension.DEADLINE_URGENCY: {'unknown': 101}}),
])
def test_mutated_typed_rule_is_recursively_revalidated(field, value):
    config = production_config()
    setattr(config.rules[0], field, value)
    result = run_py13(request(), config)
    assert result.priority_status == 'UNKNOWN'
    assert result.priority is result.overall_score is None
    assert result.validation_errors and result.human_review_required


@pytest.mark.parametrize('mutation', ['evidence', 'deadline', 'timestamp'])
def test_mutated_typed_request_and_nested_upstream_are_revalidated(mutation):
    payload = TriageAssessmentRequest.model_validate(request(
        evidence={'required_count': 1, 'available_count': 1}, py08_deadline_context=py08('ON_TRACK')))
    if mutation == 'evidence':
        payload.evidence.required_count = -1
    elif mutation == 'deadline':
        payload.py08_deadline_context.deadline_results[0].status = 'INVALID-STATUS'
    else:
        payload.assessment_timestamp = datetime(2026, 11, 11)
    result = run_py13(payload, policy())
    assert result.priority is None and result.priority_status == 'UNKNOWN'
    assert result.validation_errors
    assert result.dispute_id == 'D-1'
    assert str(result.assessment_id) == IDENTITY['assessment_id']


@pytest.mark.parametrize('counts', [{}, {'required_count': 2}, {'available_count': 1}])
def test_explicit_evidence_conflict_survives_missing_counts_and_escalates(counts):
    result = run_py13(request(evidence={**counts, 'conflict_indicators': ['conflicting-proof'],
        'missing_references': ['missing-remittance']}), policy(critical_evidence_gap_escalation=True))
    evidence = dimension(result, Dimension.EVIDENCE_COMPLETENESS)
    assert evidence.category == 'conflict'
    assert 'conflicting-proof' in evidence.source_references
    assert 'missing-remittance' in evidence.source_references
    assert 'evidence.required_count_and_available_count' in evidence.missing_information
    assert 'evidence.missing_reference:missing-remittance' in evidence.missing_information
    assert result.escalation_required and result.human_review_required
    assert 'critical_evidence_gap:conflict' in result.escalation_reasons


@pytest.mark.parametrize('overall,expected', [
    ('UNKNOWN', 'unknown'), ('CONFLICT', 'conflict'), ('RISK', 'risk_flag'), ('ON_TRACK', 'on_track'),
])
def test_deadline_category_requires_authoritative_overall_support(overall, expected):
    deadline = py08('ON_TRACK')
    deadline.update(overall_assessment_status=overall, review_reason_codes=['synthetic-source-warning'])
    result = run_py13(request(py08_deadline_context=deadline), policy())
    item = dimension(result, Dimension.DEADLINE_URGENCY)
    assert item.category == expected
    assert f'PY-08:overall_status:{overall}' in item.source_references
    assert 'PY-08:review_reason:synthetic-source-warning' in item.source_references
    if overall in {'UNKNOWN', 'CONFLICT'}:
        assert result.human_review_required


def test_unknown_deadline_retains_missing_and_invalid_event_findings():
    deadline = py08('ON_TRACK')
    deadline.update(overall_assessment_status='UNKNOWN',
        missing_event_information=['initial_payment_date'], invalid_event_information=['service_date'])
    result = run_py13(request(py08_deadline_context=deadline), policy())
    item = dimension(result, Dimension.DEADLINE_URGENCY)
    assert item.category == 'unknown'
    assert 'PY-08:missing_event:initial_payment_date' in item.missing_information
    assert 'PY-08:invalid_event:service_date' in item.missing_information


def test_confirmed_overdue_still_escalates_with_overall_unknown():
    deadline = py08('OVERDUE')
    deadline['overall_assessment_status'] = 'UNKNOWN'
    result = run_py13(request(py08_deadline_context=deadline))
    assert dimension(result, Dimension.DEADLINE_URGENCY).category == 'overdue'
    assert result.escalation_required and result.human_review_required
    assert 'PY-08:overall_status:UNKNOWN' in result.missing_information


def test_fail_is_not_an_accepted_py08_contract_status():
    # Current PY-08 contract uses RISK/UNKNOWN/CONFLICT/ON_TRACK, not FAIL.
    deadline = py08('ON_TRACK')
    deadline['overall_assessment_status'] = 'FAIL'
    result = run_py13(request(py08_deadline_context=deadline), policy())
    assert result.priority_status == 'UNKNOWN' and result.human_review_required
    assert result.validation_errors


@pytest.mark.parametrize('typed', [False, True])
def test_partial_invalid_request_preserves_individually_valid_metadata(typed):
    payload = request(evidence={'required_count': 1, 'available_count': 1})
    if typed:
        payload = TriageAssessmentRequest.model_validate(payload)
        payload.evidence.available_count = 2
    else:
        payload['evidence']['available_count'] = 2
    result = run_py13(payload, policy())
    assert result.priority_status == 'UNKNOWN'
    assert result.dispute_id == 'D-1'
    assert str(result.assessment_id) == IDENTITY['assessment_id']
    assert result.correlation_id == IDENTITY['correlation_id']
    assert result.assessment_timestamp == datetime.fromisoformat(IDENTITY['assessment_timestamp'])


@pytest.mark.parametrize('field,value', [
    ('dispute_id', ' '), ('assessment_id', 'invalid-uuid'),
    ('correlation_id', ' '), ('assessment_timestamp', '2026-11-11T00:30:00'),
])
def test_invalid_metadata_field_does_not_erase_other_valid_fields(field, value):
    result = run_py13(request(**{field: value}), policy())
    assert result.priority_status == 'UNKNOWN' and result.human_review_required
    for name, expected in dict(dispute_id='D-1', **IDENTITY).items():
        if name == field:
            continue
        actual = getattr(result, name)
        if name == 'assessment_timestamp':
            assert actual == datetime.fromisoformat(expected)
        else:
            assert str(actual) == expected


def test_fallback_missing_timestamp_is_explicitly_unavailable_not_current_time():
    payload = request(evidence={'required_count': -1})
    del payload['assessment_timestamp']
    result = run_py13(payload)
    assert result.assessment_timestamp == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert 'assessment_timestamp' in result.missing_information
    assert any('sentinel' in warning.lower() for warning in result.warnings)


@pytest.mark.parametrize('created,expected', [
    ('2026-11-10T23:30:00+00:00', 'medium'),
    ('2026-11-11T01:30:00+02:00', 'medium'),
    ('2026-11-10T18:30:00-05:00', 'medium'),
    ('2026-11-11T00:30:00+00:00', 'low'),
    ('2026-11-09T23:30:00+00:00', 'high'),
])
def test_age_uses_normalized_utc_calendar_dates(created, expected):
    result = run_py13(request(dispute_created_at=created), policy(age_medium_days=1, age_high_days=2))
    assert dimension(result, Dimension.DISPUTE_AGE).category == expected


@pytest.mark.parametrize('created', ['2026-11-11T02:31:00+02:00', '2026-11-11T00:30:00'])
def test_future_or_naive_creation_time_is_rejected(created):
    result = run_py13(request(dispute_created_at=created), policy())
    assert result.priority_status == 'UNKNOWN' and result.validation_errors
    assert result.assessment_timestamp == datetime.fromisoformat(IDENTITY['assessment_timestamp'])


@pytest.mark.parametrize('kind', ['bytes', 'depth', 'cycle', 'typed'])
def test_input_processing_is_bounded_and_keeps_identity(kind):
    payload = request()
    if kind in {'bytes', 'typed'}:
        if kind == 'typed':
            payload = TriageAssessmentRequest.model_validate(payload)
            payload.source_references = ['x' * 1_000_001]
        else:
            payload['source_references'] = ['x' * 1_000_001]
    elif kind == 'cycle':
        payload['source_references'] = [payload]
    else:
        nested = 'x'
        for _ in range(60):
            nested = [nested]
        payload['source_references'] = nested
    result = run_py13(payload, policy())
    assert result.priority_status == 'UNKNOWN' and result.human_review_required
    assert result.validation_errors
    assert str(result.assessment_id) == IDENTITY['assessment_id']


def test_single_effective_rule_and_existing_determinism_are_preserved():
    config = policy()
    expired = {**deepcopy(config['rules'][0]), 'rule_id': 'expired', 'effective_to': '2020-01-02'}
    config['rules'].append(expired)
    first = run_py13(request(), config)
    second = run_py13(request(), config)
    assert first.model_dump() == second.model_dump()
    assert first.priority_status == 'CONFIGURED' and first.selected_rule_id == 'test-policy'
    assert len(first.dimensions) == 9
    assert not first.is_legal_determination and not first.is_financial_decision
    assert not first.is_settlement_authorization


def test_dictionary_containing_mutated_typed_upstream_is_revalidated():
    payload = TriageAssessmentRequest.model_validate(request(py08_deadline_context=py08()))
    nested = payload.py08_deadline_context
    nested.deadline_results[0].status = 'INVALID-STATUS'
    result = run_py13(request(py08_deadline_context=nested), policy())
    assert result.priority_status == 'UNKNOWN' and result.validation_errors


def test_rule_collection_has_a_technical_processing_bound():
    config = policy()
    config['rules'] = [{**deepcopy(config['rules'][0]), 'rule_id': f'synthetic-{i}'} for i in range(101)]
    result = run_py13(request(), config)
    assert result.priority_status == 'UNKNOWN' and result.validation_errors


def test_direct_service_cannot_bypass_nested_rule_validation():
    from pydantic import ValidationError
    from app.modules.payer_preidr.agents.py13_dispute_triage.service import assess_triage
    config = production_config()
    config.rules[0].owner = None
    with pytest.raises(ValidationError):
        assess_triage(TriageAssessmentRequest.model_validate(request()), config)


def test_calculation_failure_preserves_identity_and_timestamp(monkeypatch):
    from app.modules.payer_preidr.agents.py13_dispute_triage import graph

    def fail(*args):
        raise RuntimeError('synthetic service failure')

    monkeypatch.setattr(graph, 'assess_triage', fail)
    result = run_py13(request(), policy())
    assert result.priority_status == 'UNKNOWN'
    assert result.human_review_reasons == ['assessment_execution_failed']
    assert result.validation_errors == ['assessment_execution_failed']
    assert str(result.assessment_id) == IDENTITY['assessment_id']
    assert result.correlation_id == IDENTITY['correlation_id']
    assert result.assessment_timestamp == datetime.fromisoformat(IDENTITY['assessment_timestamp'])


def test_extreme_weight_validation_fails_closed_without_losing_identity():
    result = run_py13(request(), policy(weights={Dimension.DEADLINE_URGENCY.value: '1e1000000'}))
    assert result.priority_status == 'UNKNOWN' and result.validation_errors
    assert str(result.assessment_id) == IDENTITY['assessment_id']
