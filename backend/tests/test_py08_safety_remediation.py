"""Synthetic safety regressions; no legal timing rules or live databases."""
from copy import deepcopy
from datetime import date
from itertools import permutations
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py08_deadline_compliance import agent, graph, service
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import (
    DeadlineAssessmentRequest, DeadlineRuleConfig, EventType,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.adapters import adapt_py08
from test_py07_source_adapters import scope, DISPUTE
from test_py08_deadline_compliance import request, event, rule, config


@pytest.fixture(params=["service", "graph"])
def assess(request):
    if request.param == "graph":
        return agent.run_py08
    return lambda payload, cfg: service.assess_deadlines(
        DeadlineAssessmentRequest.model_validate(payload),
        cfg if isinstance(cfg, DeadlineRuleConfig) else DeadlineRuleConfig.model_validate(cfg))


def pause(identity, start, end, approval="approved", **changes):
    return dict(record_id=identity, kind="pause", approval_status=approval,
                source_reference=f"source-{identity}", start_date=start, end_date=end,
                evidence_references=[f"proof-{identity}"], **changes)


def extension(identity, days=2, approval="approved", **changes):
    return dict(record_id=identity, kind="extension", approval_status=approval,
                source_reference=f"source-{identity}", duration_days=days,
                evidence_references=[f"proof-{identity}"], **changes)


def due(result):
    return result.deadline_results[0].calculated_due_date


def test_pause_order_independent_when_first_pause_reaches_second(assess):
    items = [pause("early", "2026-11-11", "2026-11-12"),
             pause("later", "2026-11-14", "2026-11-15")]
    results = [assess(request([event()], extensions_and_pauses=list(order)),
                      config(rule(adjustments="pause_approved_intervals")))
               for order in permutations(items)]
    assert {due(r) for r in results} == {date(2026, 11, 17)}
    assert all({"proof-early", "proof-later"} <= set(r.deadline_results[0].evidence_references)
               for r in results)


@pytest.mark.parametrize("kind", ["pause", "extension"])
def test_same_adjustment_identity_applied_once_and_provenance_merged(assess, kind):
    original = pause("one", "2026-11-11", "2026-11-12") if kind == "pause" else extension("one")
    duplicate = {**original, "source_reference": "second-source", "evidence_references": ["second-proof"]}
    result = assess(request([event()], extensions_and_pauses=[original, duplicate]), config(rule(
        adjustments="pause_approved_intervals" if kind == "pause" else "add_approved_days")))
    assert due(result) == date(2026, 11, 15)
    assert {"proof-one", "second-proof"} <= set(result.deadline_results[0].evidence_references)
    assert {"source-one", "second-source"} <= set(result.source_references)


def test_overlapping_pauses_count_union_once(assess):
    items = [pause("a", "2026-11-11", "2026-11-12"),
             pause("b", "2026-11-12", "2026-11-14")]
    for order in permutations(items):
        result = assess(request([event()], extensions_and_pauses=list(order)),
                        config(rule(adjustments="pause_approved_intervals")))
        assert due(result) == date(2026, 11, 17)
        assert {"proof-a", "proof-b"} <= set(result.deadline_results[0].evidence_references)


@pytest.mark.parametrize("kind", ["pause", "extension"])
def test_inconsistent_reused_adjustment_identity_is_conflict(assess, kind):
    one = pause("one", "2026-11-11", "2026-11-12") if kind == "pause" else extension("one")
    two = {**one, **({"end_date": "2026-11-13"} if kind == "pause" else {"duration_days": 3})}
    result = assess(request([event()], extensions_and_pauses=[one, two]), config(rule(
        adjustments="pause_approved_intervals" if kind == "pause" else "add_approved_days")))
    assert result.overall_assessment_status == "CONFLICT" and due(result) is None
    assert "adjustment_identity_conflict" in result.review_reason_codes


@pytest.mark.parametrize("approval", ["approved", "pending", "rejected"])
@pytest.mark.parametrize("kind", ["pause", "extension"])
def test_adjustments_after_reachable_deadline_do_not_affect_it(assess, approval, kind):
    item = (pause("future", "2099-01-01", "2099-01-02", approval) if kind == "pause"
            else extension("future", approval=approval, start_date="2099-01-01"))
    result = assess(request([event()], extensions_and_pauses=[item]), config(rule(
        human_review=False, adjustments="pause_approved_intervals" if kind == "pause" else "add_approved_days")))
    assert due(result) == date(2026, 11, 13)
    assert result.overall_assessment_status == "ON_TRACK" and not result.human_review_required
    assert "proof-future" not in result.deadline_results[0].evidence_references


def test_excluded_trigger_day_is_not_paused(assess):
    result = assess(request([event()], extensions_and_pauses=[pause("trigger", "2026-11-10", "2026-11-10")]),
                    config(rule(adjustments="pause_approved_intervals")))
    assert due(result) == date(2026, 11, 13)


@pytest.mark.parametrize("before,after", [
    (EventType.OPEN_NEGOTIATION_START_DATE, EventType.OPEN_NEGOTIATION_END_DATE),
    (EventType.OPEN_NEGOTIATION_START_DATE, EventType.NEGOTIATION_RESOLUTION_DATE),
    (EventType.OPEN_NEGOTIATION_NOTICE_SENT_DATE, EventType.OPEN_NEGOTIATION_NOTICE_RECEIVED_DATE),
    (EventType.IDR_INITIATION_DATE, EventType.IDR_SUBMISSION_DATE),
    (EventType.IDR_SUBMISSION_DATE, EventType.IDR_DETERMINATION_DATE),
    (EventType.IDR_INITIATION_DATE, EventType.IDR_DETERMINATION_DATE),
])
def test_impossible_event_chronology_never_on_track(assess, before, after):
    payload = request([event(kind=before, day="2026-11-10"), event(kind=after, day="2026-11-09")])
    result = assess(payload, config(rule(basis=before, human_review=False)))
    assert result.overall_assessment_status == "CONFLICT" and result.human_review_required
    assert due(result) is None and {before, after} <= set(result.conflicting_event_information)
    assert "event_chronology_conflict" in result.review_reason_codes


def test_chronology_checked_without_active_rules(assess):
    result = assess(request([event(), event(kind=EventType.OPEN_NEGOTIATION_END_DATE, day="2026-11-01")]), config())
    assert result.overall_assessment_status == "CONFLICT"


def test_identical_rule_definitions_execute_once(assess):
    result = assess(request([event()]), config(rule(), deepcopy(rule())))
    assert len(result.deadline_results) == 1


def test_inconsistent_rule_id_version_rejected_before_execution():
    cfg = config(rule(duration=3), rule(duration=9))
    with pytest.raises(ValidationError):
        DeadlineRuleConfig.model_validate(cfg)
    result = agent.run_py08(request([event()]), cfg)
    assert result.overall_assessment_status == "UNKNOWN" and result.validation_errors
    assert all(row.calculated_due_date is None for row in result.deadline_results)


@pytest.mark.parametrize("bound", ["applicability_from", "applicability_to"])
def test_applicability_window_requires_controlling_event(bound):
    cfg = config(rule(**{bound: "2099-01-01"}))
    with pytest.raises(ValidationError):
        DeadlineRuleConfig.model_validate(cfg)
    result = agent.run_py08(request([event()]), cfg)
    assert result.overall_assessment_status == "UNKNOWN" and result.human_review_required


@pytest.mark.parametrize("availability,status", [("missing", "UNKNOWN"), ("invalid", "UNKNOWN"), ("conflict", "CONFLICT")])
def test_applicability_event_must_be_available(assess, availability, status):
    result = assess(request([event(), event(kind=EventType.SERVICE_DATE, event_date=None, availability=availability)]),
                    config(rule(applicability_event=EventType.SERVICE_DATE, applicability_from="2026-01-01")))
    assert result.overall_assessment_status == status and due(result) is None


@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("failure", ["exception", "invalid_response"])
def test_public_boundary_preserves_identity_and_safe_errors(monkeypatch, typed, failure):
    payload = request([event()])
    value = DeadlineAssessmentRequest.model_validate(payload) if typed else payload
    builder = Mock(side_effect=RuntimeError("private-details")) if failure == "exception" else Mock()
    if failure == "invalid_response":
        builder.return_value.invoke.return_value = {"response": {"secret": "private-details"}}
    monkeypatch.setattr(agent, "build_py08_graph", builder)
    result = agent.run_py08(value)
    assert (result.dispute_id, str(result.assessment_id), result.correlation_id) == (
        payload["dispute_id"], payload["assessment_id"], payload["correlation_id"])
    assert result.assessment_timestamp == DeadlineAssessmentRequest.model_validate(payload).assessment_timestamp
    assert result.overall_assessment_status == "UNKNOWN" and result.validation_errors
    assert "private-details" not in str(result.model_dump())


@pytest.mark.parametrize("node", ["_validate_request", "_normalize_events", "_select_approved_rules", "_evaluate_deadline_rules",
    "_calculate_deadlines", "_assess_compliance", "_determine_review_requirement"])
def test_every_graph_node_failure_is_terminal_and_preserves_context(monkeypatch, node):
    def fail(*args):
        raise RuntimeError("private-details")
    monkeypatch.setattr(graph, node, fail)
    payload = request([event()])
    result = agent.run_py08(payload, config(rule()))
    assert result.overall_assessment_status == "UNKNOWN" and result.validation_errors
    assert str(result.assessment_id) == payload["assessment_id"]
    assert result.assessment_timestamp == DeadlineAssessmentRequest.model_validate(payload).assessment_timestamp
    assert result.ruleset_version == ("py08-empty-production-v1" if node == "_validate_request" else "py08-test-ruleset")
    assert "private-details" not in str(result.model_dump())


def test_direct_service_failure_returns_identified_unknown(monkeypatch):
    monkeypatch.setattr(service, "_evaluate_rule", Mock(side_effect=RuntimeError("private-details")))
    payload = DeadlineAssessmentRequest.model_validate(request([event()]))
    result = service.assess_deadlines(payload, DeadlineRuleConfig.model_validate(config(rule())))
    assert result.assessment_id == payload.assessment_id and result.validation_errors
    assert result.overall_assessment_status == "UNKNOWN" and result.human_review_required


@pytest.mark.parametrize("zone,day", [("America/Los_Angeles", "2026-11-09"), ("Asia/Kolkata", "2026-11-10")])
def test_py07_adapter_and_py08_agree_on_valid_local_event_day(zone, day):
    payload = request([event(event_date=day, event_timestamp="2026-11-10T00:30:00Z", timezone_name=zone)], dispute_id=DISPUTE)
    assert agent.run_py08(payload, config(rule())).overall_assessment_status != "CONFLICT"
    result = adapt_py08(scope(), payload, source_claim_number="000123")
    assert result.status == "available"
    assert any(row.raw_value == date.fromisoformat(day) for row in result.observations)


def test_impossible_business_calendar_rejected():
    with pytest.raises(ValidationError):
        DeadlineRuleConfig(weekend_weekdays=list(range(7)))


@pytest.mark.parametrize("mode", ["calendar_days", "business_days"])
def test_excessive_duration_fails_closed_with_explicit_limit(assess, mode):
    result = assess(request([event()]), config(rule(duration=1_000_000, mode=mode,
        holiday_ref="synthetic" if mode == "business_days" else None), holidays={"synthetic": []}))
    assert result.overall_assessment_status == "UNKNOWN" and due(result) is None
    assert "calculation_limit_exceeded" in result.review_reason_codes


def test_calendar_overflow_fails_closed_in_direct_service(assess):
    result = assess(request([event(day="9999-12-30")]), config(rule(duration=3)))
    assert result.overall_assessment_status == "UNKNOWN" and result.human_review_required


def test_business_pause_at_date_max_does_not_overflow_counting():
    cfg = DeadlineRuleConfig(weekend_weekdays=[])
    assert service._count_eligible_days(date.max, date.max, "business_days", cfg, set()) == 1


def test_extensions_are_order_independent_when_dates_become_reachable(assess):
    items = [extension("early", 2), extension("later", 1, start_date="2026-11-14")]
    for order in permutations(items):
        result = assess(request([event()], extensions_and_pauses=list(order)),
                        config(rule(adjustments="add_approved_days")))
        assert due(result) == date(2026, 11, 16)


def test_overlapping_business_pauses_use_union_and_explicit_calendar(assess):
    items = [pause("a", "2026-11-11", "2026-11-13"), pause("b", "2026-11-12", "2026-11-16")]
    for order in permutations(items):
        result = assess(request([event()], extensions_and_pauses=list(order)), config(rule(
            duration=3, mode="business_days", holiday_ref="synthetic", adjustments="pause_approved_intervals"),
            holidays={"synthetic": ["2026-11-12"]}))
        # Base due: Monday 16th; paused working days: 11th, 13th, 16th.
        assert due(result) == date(2026, 11, 19)


def test_pending_pause_already_covered_by_approved_pause_is_irrelevant(assess):
    items = [pause("z-approved", "2026-11-11", "2026-11-13"),
             pause("a-pending", "2026-11-11", "2026-11-12", "pending")]
    for order in permutations(items):
        result = assess(request([event()], extensions_and_pauses=list(order)),
                        config(rule(adjustments="pause_approved_intervals")))
        assert due(result) == date(2026, 11, 16)


def test_same_day_reversed_aware_timestamps_are_chronology_conflict(assess):
    events = [event(event_date=None, event_timestamp="2026-11-10T15:00:00Z"),
              event(kind=EventType.OPEN_NEGOTIATION_END_DATE, event_date=None,
                    event_timestamp="2026-11-10T14:00:00Z")]
    result = assess(request(events), config(rule(human_review=False)))
    assert result.overall_assessment_status == "CONFLICT" and due(result) is None


def test_mutated_config_cannot_bypass_rule_definition_checks(assess):
    cfg = DeadlineRuleConfig.model_validate(config(rule()))
    cfg.rules.append(cfg.rules[0].model_copy(update={"duration_days": 9}))
    result = assess(request([event()]), cfg)
    assert result.overall_assessment_status == "UNKNOWN" and result.validation_errors


@pytest.mark.parametrize("typed", [False, True])
def test_invalid_config_preserves_valid_request_identity_and_timestamp(typed):
    payload = request([event()])
    value = DeadlineAssessmentRequest.model_validate(payload) if typed else payload
    result = agent.run_py08(value, config(rule(applicability_from="2099-01-01")))
    assert result.overall_assessment_status == "UNKNOWN" and result.validation_errors
    assert (result.dispute_id, str(result.assessment_id), result.correlation_id) == (
        payload["dispute_id"], payload["assessment_id"], payload["correlation_id"])
    assert result.assessment_timestamp == DeadlineAssessmentRequest.model_validate(payload).assessment_timestamp


def test_py07_still_rejects_actual_timezone_date_conflict():
    payload = request([event(event_date="2026-11-10", event_timestamp="2026-11-10T00:30:00Z",
                             timezone_name="America/Los_Angeles")], dispute_id=DISPUTE)
    assert agent.run_py08(payload, config(rule())).overall_assessment_status == "CONFLICT"
    assert adapt_py08(scope(), payload, source_claim_number="000123").status == "malformed"


def test_valid_date_only_order_and_offset_monitoring_semantics_unchanged(assess):
    events = [event(), event(kind=EventType.OPEN_NEGOTIATION_END_DATE, day="2026-11-11")]
    utc = assess(request(events, assessment_timestamp="2026-11-13T00:30:00Z"), config(rule()))
    offset = assess(request(events, assessment_timestamp="2026-11-12T16:30:00-08:00"), config(rule()))
    assert due(utc) == due(offset) == date(2026, 11, 13)
    assert utc.deadline_results[0].status == "DUE"
    assert offset.deadline_results[0].status == "ON_TRACK"


def test_business_day_scan_limit_is_explicit(assess):
    holidays = [(date(2026, 11, 10) + service.timedelta(days=i)).isoformat() for i in range(36_601)]
    result = assess(request([event()]), config(rule(duration=1, mode="business_days", holiday_ref="synthetic"),
        holidays={"synthetic": holidays}))
    assert result.overall_assessment_status == "UNKNOWN"
    assert "calculation_limit_exceeded" in result.review_reason_codes


def test_approved_pause_on_nonworking_days_adds_no_days(assess):
    result = assess(request([event()], extensions_and_pauses=[pause("weekend", "2026-11-14", "2026-11-15")]),
                    config(rule(duration=4, mode="business_days", holiday_ref="synthetic",
                                adjustments="pause_approved_intervals"), holidays={"synthetic": []}))
    assert due(result) == date(2026, 11, 16)


def test_adjustments_for_other_rule_and_rejected_records_do_not_apply(assess):
    items = [extension("other", rule_ids=["OTHER"]), extension("rejected", approval="rejected")]
    assert due(assess(request([event()], extensions_and_pauses=items), config(rule(adjustments="add_approved_days")))) == date(2026, 11, 13)


def test_cumulative_extensions_cannot_escape_calculation_horizon(assess):
    result = assess(request([event()], extensions_and_pauses=[extension("a", 20_000), extension("b", 20_000)]),
                    config(rule(adjustments="add_approved_days")))
    assert due(result) is None and result.overall_assessment_status == "UNKNOWN"
    assert "calculation_limit_exceeded" in result.review_reason_codes


def test_runtime_mutation_cannot_remove_applicability_controller(assess):
    cfg = DeadlineRuleConfig.model_validate(config(rule(applicability_event=EventType.SERVICE_DATE,
                                                        applicability_from="2099-01-01")))
    cfg.rules[0].applicability_event = None
    result = assess(request([event()]), cfg)
    assert result.overall_assessment_status == "UNKNOWN" and result.validation_errors
