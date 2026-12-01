"""Synthetic safety regressions; no legal batching criteria or database access."""
from copy import deepcopy
from datetime import date, datetime, timezone
from unittest.mock import patch

import pytest

from app.modules.payer_preidr.agents.py11_batching import run_py11
from app.modules.payer_preidr.agents.py11_batching import agent, graph, service, schemas
from app.modules.payer_preidr.agents.py11_batching.schemas import BatchAssessmentRequest, BatchingConfig
from test_py11_batching import item, request, rule, config


def blocked(result):
    assert result.overall_status.value in {'UNKNOWN', 'CONFLICT'}
    assert result.human_review_required
    assert not result.proposed_groups


def identities(result, payload):
    assert result.dispute_id == payload['dispute_id']
    assert str(result.assessment_id) == str(payload['assessment_id'])
    assert result.correlation_id == payload['correlation_id']
    assert result.assessment_timestamp == datetime.fromisoformat(payload['assessment_timestamp'])
    assert {row.line_item_id for row in result.unassigned_line_items} == {'a', 'b'}


def test_blank_required_matching_facts_cannot_pass():
    result = run_py11(request([item('a', encounter=''), item('b', encounter='')]), config(rule()))
    blocked(result)


def test_mutated_typed_rule_governance_is_revalidated():
    settings = BatchingConfig.model_validate(config(rule(fixture_only=False, owner='synthetic-owner', approver='synthetic-approver')))
    settings.rules[0].owner = None
    settings.rules[0].approver = None
    result = run_py11(BatchAssessmentRequest.model_validate(request([item('a'), item('b')])), settings)
    blocked(result)


def test_delimiter_memberships_have_distinct_canonical_group_ids():
    left = run_py11(request([item('a|b'), item('c')]), config(rule()))
    right = run_py11(request([item('a'), item('b|c')]), config(rule()))
    assert left.proposed_groups and right.proposed_groups
    assert left.proposed_groups[0].group_id != right.proposed_groups[0].group_id


def test_outer_execution_failure_preserves_typed_request_identity_and_lines():
    payload = request([item('a'), item('b')])
    with patch.object(agent, 'build_py11_graph', side_effect=RuntimeError('private-execution-detail')):
        result = run_py11(BatchAssessmentRequest.model_validate(payload))
    blocked(result)
    identities(result, payload)
    assert 'private-execution-detail' not in result.model_dump_json()


def test_dictionary_validation_failure_preserves_valid_supplied_timestamp():
    payload = request([item('a'), item('b')])
    result = run_py11(payload, {'unexpected_field': 'private-config-detail'})
    blocked(result)
    identities(result, payload)
    assert 'private-config-detail' not in result.model_dump_json()


@pytest.mark.parametrize('field', ['encounter_id', 'service_code', 'provider_id', 'specialty', 'claim_reference'])
@pytest.mark.parametrize('value', ['', '   ', False, 123, [], {}])
def test_required_identifier_facts_are_nonblank_strings(field, value):
    rows = [item('a'), item('b')]
    for row in rows:
        row[field] = {'availability': 'available', 'value': value}
    blocked(run_py11(request(rows), config(rule(criteria=[{'field': field, 'mode': 'must_match'}]))))


@pytest.mark.parametrize('value', [True, 20261001, 1.5, '20261001', '2026-W40-4', '2026-02-30', [], {}])
def test_service_dates_are_strict_calendar_dates(value):
    blocked(run_py11(request([item('a', service_date=value), item('b')]), config(rule())))


@pytest.mark.parametrize('field,value', [('line_item_id', ' '), ('line_item_id', 'a\x00b'),
    ('line_item_id', 'x'*257), ('dispute_id', ' '), ('correlation_id', 'x'*257)])
def test_invalid_identifiers_fail_closed(field, value):
    payload = request([item('a'), item('b')])
    if field == 'line_item_id':
        payload['line_items'][0][field] = value
    else:
        payload[field] = value
    blocked(run_py11(payload, config(rule())))


@pytest.mark.parametrize('value,zone', [(datetime(2026,10,1,0,30,tzinfo=timezone.utc), None),
    ('2026-10-01T00:30:00+00:00', None), (datetime(2026,10,1,0,30), 'America/Los_Angeles'),
    (datetime(2026,10,1,0,30,tzinfo=timezone.utc), 'invalid/timezone')])
def test_datetime_service_dates_require_aware_time_and_explicit_governing_zone(value, zone):
    settings = config(rule(criteria=[{'field':'service_date','mode':'must_match'}]))
    if zone is not None:
        settings['governing_timezone'] = zone
    blocked(run_py11(request([item('a', service_date=value), item('b', service_date='2026-09-30')]), settings))


@pytest.mark.parametrize('value', [datetime(2026,10,1,0,30,tzinfo=timezone.utc), '2026-10-01T02:30:00+02:00'])
def test_explicit_zone_conversion_preserves_original_input_and_date_only_semantics(value):
    payload = request([item('a', service_date=value), item('b', service_date='2026-09-30')])
    original = deepcopy(payload)
    settings = config(rule(criteria=[{'field':'service_date','mode':'must_match'}],
        applicability_date_basis='service_date', effective_from='2026-09-30', effective_to='2026-09-30'))
    settings['governing_timezone'] = 'America/Los_Angeles'
    result = run_py11(payload, settings)
    assert result.overall_status.value == 'PASS'
    assert result.proposed_groups[0].included_line_item_ids == ['a', 'b']
    assert payload == original
    assert 'America/Los_Angeles' in ' '.join(result.warnings)


@pytest.mark.parametrize('day', [date(2026,3,8), date(2026,11,1)])
def test_date_only_facts_remain_dates_across_dst_boundaries(day):
    settings = config(rule(criteria=[{'field':'service_date','mode':'must_match'}]))
    settings['governing_timezone'] = 'America/Los_Angeles'
    payload = request([item('a', service_date=day), item('b', service_date=day.isoformat())])
    assert run_py11(payload, settings).overall_status.value == 'PASS'
    assert payload['line_items'][0]['service_date']['value'] == day


@pytest.mark.parametrize('boundary', ['graph', 'service'])
def test_typed_request_and_nested_rule_constraints_are_revalidated(boundary):
    payload = BatchAssessmentRequest.model_validate(request([item('a'), item('b')]))
    settings = BatchingConfig.model_validate(config(rule()))
    settings.rules[0].max_line_count = 0
    blocked((run_py11 if boundary == 'graph' else service.assess_batching)(payload, settings))
    settings = BatchingConfig.model_validate(config(rule()))
    payload.line_items[0].encounter_id.value = False
    blocked((run_py11 if boundary == 'graph' else service.assess_batching)(payload, settings))


@pytest.mark.parametrize('payload_type', ['dict', 'typed'])
@pytest.mark.parametrize('failure', ['outer', 'node'])
def test_all_execution_paths_preserve_metadata_and_sanitize_exceptions(payload_type, failure):
    payload = request([item('a'), item('b')])
    value = BatchAssessmentRequest.model_validate(payload) if payload_type == 'typed' else payload
    target, name = (agent, 'build_py11_graph') if failure == 'outer' else (graph, 'assess_batching')
    with patch.object(target, name, side_effect=RuntimeError('private-failure-content')):
        result = run_py11(value, config(rule()))
    blocked(result)
    identities(result, payload)
    assert result.validation_errors
    assert 'private-failure-content' not in result.model_dump_json()


@pytest.mark.parametrize('raw_lines', [None, 123, 'private-malformed-lines'])
def test_malformed_line_collection_cannot_break_the_error_response(raw_lines):
    payload = request([])
    payload['line_items'] = raw_lines
    with patch.object(agent, 'build_py11_graph', side_effect=RuntimeError('private')):
        result = run_py11(payload)
    blocked(result)
    assert result.dispute_id == payload['dispute_id']
    assert result.assessment_timestamp == datetime.fromisoformat(payload['assessment_timestamp'])


def test_group_identity_is_order_independent_and_binds_rule_version():
    payload = request([item('a|b'), item('c')])
    first = run_py11(payload, config(rule())).proposed_groups[0].group_id
    payload['line_items'].reverse()
    assert run_py11(payload, config(rule())).proposed_groups[0].group_id == first
    newer = rule(); newer['rule_version'] = 'fixture-v2'
    assert run_py11(payload, config(newer)).proposed_groups[0].group_id != first


def test_oversized_request_is_rejected_before_any_pairwise_work(monkeypatch):
    payload = request([item(f'line-{i}') for i in range(schemas.MAX_REQUEST_LINE_ITEMS+1)])
    def forbidden(*args):
        pytest.fail('Duplicate screening must not run on rejected input')
    monkeypatch.setattr(service, '_detect_duplicates', forbidden)
    result = run_py11(payload, config(rule()))
    blocked(result)
    assert len(result.unassigned_line_items) <= schemas.MAX_REQUEST_LINE_ITEMS
    assert 'line_reference_limit_exceeded' in result.warnings


def test_pair_budget_fails_closed_before_partial_screening(monkeypatch):
    monkeypatch.setattr(service, 'MAX_DUPLICATE_PAIR_CHECKS', 0)
    result = run_py11(request([item('a'), item('b')]), config(rule()))
    blocked(result)
    assert any('duplicate_pair_limit_exceeded' in error for error in result.validation_errors)


def test_request_metadata_size_is_bounded():
    payload = request([item('a'), item('b')])
    payload['plan_context'] = {'synthetic': 'x'*(schemas.MAX_REQUEST_BYTES+1)}
    blocked(run_py11(payload, config(rule())))


def test_production_registry_remains_empty():
    from app.modules.payer_preidr.agents.py11_batching.rules import PRODUCTION_BATCHING_RULES, default_config
    assert PRODUCTION_BATCHING_RULES == () and default_config().rules == []


def test_maximum_sized_minimal_request_remains_supported():
    payload = request([{'line_item_id': f'line-{i}'} for i in range(schemas.MAX_REQUEST_LINE_ITEMS)])
    result = run_py11(payload)
    blocked(result)
    assert not result.validation_errors  # Empty production rules, not a size error.
    assert len(result.unassigned_line_items) == schemas.MAX_REQUEST_LINE_ITEMS


def test_source_metadata_cannot_supply_governing_timezone_authority():
    payload = request([item('a', service_date='2026-10-01T00:30:00+00:00'), item('b')])
    payload['line_items'][0]['provenance'] = {'governing_timezone': 'America/Los_Angeles'}
    blocked(run_py11(payload, config(rule())))


@pytest.mark.parametrize('typed', [False, True])
def test_invalid_graph_response_preserves_available_input(typed):
    payload = request([item('a'), item('b')])
    value = BatchAssessmentRequest.model_validate(payload) if typed else payload
    from unittest.mock import Mock
    with patch.object(agent, 'build_py11_graph', return_value=Mock(invoke=lambda _: {'response': {'private': 'do-not-expose'}})):
        result = run_py11(value)
    blocked(result)
    identities(result, payload)
    assert 'response_validation_error' in result.validation_errors
    assert 'do-not-expose' not in result.model_dump_json()


def test_direct_service_failure_preserves_metadata_and_sanitizes_errors(monkeypatch):
    payload = request([item('a'), item('b')])
    def fail(*args):
        raise RuntimeError('private-service-detail')
    monkeypatch.setattr(service, '_assess_validated', fail)
    result = service.assess_batching(BatchAssessmentRequest.model_validate(payload))
    blocked(result)
    identities(result, payload)
    assert 'private-service-detail' not in result.model_dump_json()


def test_recursive_metadata_fails_closed_within_structure_budget():
    payload = request([item('a'), item('b')])
    payload['plan_context'] = {}
    payload['plan_context']['loop'] = payload['plan_context']
    result = run_py11(payload, config(rule()))
    blocked(result)
    identities(result, payload)


def test_config_size_is_bounded_before_rule_selection():
    settings = config(rule())
    settings['rules'][0]['description'] = 'x'*(schemas.MAX_REQUEST_BYTES+1)
    blocked(run_py11(request([item('a'), item('b')]), settings))


@pytest.mark.parametrize('typed_model', ['request', 'config'])
def test_typed_payload_budgets_are_checked_before_recursive_serialization(typed_model):
    payload = request([item('a'), item('b')])
    settings = config(rule())
    model = BatchAssessmentRequest if typed_model == 'request' else BatchingConfig
    if typed_model == 'request':
        payload = model.model_validate(payload)
        payload.plan_context['oversized'] = 'x'*(schemas.MAX_REQUEST_BYTES+1)
    else:
        settings = model.model_validate(settings)
        settings.rules[0].description = 'x'*(schemas.MAX_REQUEST_BYTES+1)
    with patch.object(model, 'model_dump', side_effect=AssertionError('Must reject before recursive serialization')) as dump:
        result = run_py11(payload, settings)
    blocked(result)
    dump.assert_not_called()
