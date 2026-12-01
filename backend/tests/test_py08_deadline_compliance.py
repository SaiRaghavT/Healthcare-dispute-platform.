from copy import deepcopy
from datetime import date, datetime

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py08_deadline_compliance import (
    AssessmentStatus,
    DateEvent,
    DeadlineAssessmentRequest,
    DeadlineRule,
    DeadlineRuleConfig,
    DeadlineStatus,
    EventAvailability,
    EventType,
    run_py08,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.rules import (
    PRODUCTION_DEADLINE_RULES,
    default_config,
)


AS_OF = "2026-11-10T12:00:00+00:00"


def request(events=None, **overrides):
    payload = {
        "dispute_id": "DISP-8",
        "assessment_id": "00000000-0000-0000-0000-000000000008",
        "correlation_id": "corr-8",
        "assessment_timestamp": AS_OF,
        "events": events or [],
    }
    payload.update(overrides)
    return payload


def event(kind=EventType.OPEN_NEGOTIATION_START_DATE, day="2026-11-10", **overrides):
    payload = {
        "event_type": kind,
        "event_date": day,
        "availability": "available",
        "source_reference": "test-fixture",
        "observed_at": "2026-11-10T12:01:00+00:00",
        "evidence_references": [f"ev-{kind.value}"],
    }
    payload.update(overrides)
    return payload


def rule(*, duration=3, rule_id="TEST-DEADLINE", basis=EventType.OPEN_NEGOTIATION_START_DATE,
         mode="calendar_days", start="exclude", required=None, fixture_only=True,
         effective_from=None, effective_to=None, effective_basis=None,
         applicability_event=None, applicability_from=None, applicability_to=None,
         adjustments="none", holiday_ref=None, human_review=True, enabled=True,
         approval_status="approved"):
    return {
        "rule_id": rule_id,
        "name": "Artificial test deadline",
        "description": "Test-only arithmetic fixture; not a legal deadline.",
        "rule_version": "fixture-v1",
        "approval_status": approval_status,
        "source_reference": "test-fixture://not-a-regulatory-source",
        "source_pinpoint": "test only",
        "effective_from": effective_from,
        "effective_to": effective_to,
        "effective_date_basis": effective_basis,
        "applicability_event": applicability_event,
        "applicability_from": applicability_from,
        "applicability_to": applicability_to,
        "date_basis": basis,
        "required_events": required or [],
        "duration_days": duration,
        "calculation_mode": mode,
        "start_date_semantics": start,
        "holiday_calendar_reference": holiday_ref,
        "adjustment_handling": adjustments,
        "enabled": enabled,
        "human_review_required": human_review,
        "fixture_only": fixture_only,
    }


def config(*rules, approaching=None, holidays=None, allow_test_fixtures=True):
    return {
        "ruleset_version": "py08-test-ruleset",
        "rules": list(rules),
        "allow_test_fixtures": allow_test_fixtures,
        "approaching_within_days": approaching,
        "holiday_calendars": holidays or {},
        "software_version": "test",
    }


def result_for(response, rule_id="TEST-DEADLINE"):
    return next(row for row in response.deadline_results if row.rule_id == rule_id)


def decision_fields(response):
    data = response.model_dump(mode="json")
    data.pop("assessment_timestamp")
    return data


def test_valid_request_with_empty_production_registry_returns_unknown():
    result = run_py08(request([event()]))
    assert result.overall_assessment_status == AssessmentStatus.UNKNOWN
    assert result.deadline_results[0].status == DeadlineStatus.UNKNOWN
    assert "no_applicable_approved_deadline_rule" in result.review_reason_codes
    assert result.human_review_required is True


def test_no_applicable_approved_rule_never_calculates_a_deadline():
    result = run_py08(request([event()]), config(rule(enabled=False)))
    assert result.overall_assessment_status == AssessmentStatus.UNKNOWN
    assert result.deadline_results[0].calculated_due_date is None


def test_test_only_calendar_day_calculation():
    result = run_py08(request([event()]), config(rule(duration=3)))
    deadline = result_for(result)
    assert deadline.calculated_due_date == date(2026, 11, 13)
    assert deadline.status == DeadlineStatus.ON_TRACK
    assert "3 calendar days" in deadline.calculation_explanation


def test_test_only_business_day_calculation_uses_configured_holidays():
    holidays = {"fixture-calendar": [date(2026, 11, 11)]}
    result = run_py08(request([event(day="2026-11-09")]), config(
        rule(duration=3, mode="business_days", holiday_ref="fixture-calendar"), holidays=holidays
    ))
    assert result_for(result).calculated_due_date == date(2026, 11, 13)


@pytest.mark.parametrize("semantics,expected", [
    ("include", date(2026, 11, 12)),
    ("exclude", date(2026, 11, 13)),
])
def test_start_date_inclusion_and_exclusion(semantics, expected):
    result = run_py08(request([event()]), config(rule(duration=3, start=semantics)))
    assert result_for(result).calculated_due_date == expected


def test_missing_triggering_event_is_unknown_without_fabricated_due_date():
    result = run_py08(request([]), config(rule()))
    deadline = result_for(result)
    assert deadline.status == DeadlineStatus.UNKNOWN
    assert deadline.calculated_due_date is None
    assert deadline.missing_events == [EventType.OPEN_NEGOTIATION_START_DATE]


def test_invalid_date_input_returns_structured_validation_error():
    result = run_py08(request([event(day="not-a-date")]))
    assert result.overall_assessment_status == AssessmentStatus.UNKNOWN
    assert result.validation_errors
    assert result.human_review_required is True
    assert "not-a-date" not in str(result.model_dump())


def test_explicit_invalid_event_date_is_reported_as_unknown():
    result = run_py08(request([event(event_date=None, availability="invalid")]), config(rule()))
    assert result_for(result).status == DeadlineStatus.UNKNOWN
    assert result.invalid_event_information == [EventType.OPEN_NEGOTIATION_START_DATE]


def test_conflicting_event_dates_return_conflict():
    result = run_py08(request([
        event(day="2026-11-10"), event(day="2026-11-11", evidence_references=["ev-second"])
    ]), config(rule()))
    assert result.overall_assessment_status == AssessmentStatus.CONFLICT
    assert result_for(result).status == DeadlineStatus.CONFLICT
    assert result.conflicting_event_information == [EventType.OPEN_NEGOTIATION_START_DATE]
    assert result.human_review_required is True


def test_conflicting_supplied_dates_are_reported_even_without_an_active_rule():
    result = run_py08(request([
        event(day="2026-11-10"), event(day="2026-11-11", evidence_references=["ev-second"])
    ]))
    assert result.overall_assessment_status == AssessmentStatus.CONFLICT
    assert result.conflicting_event_information == [EventType.OPEN_NEGOTIATION_START_DATE]


def test_approved_test_extension_adjusts_due_date():
    extension = {
        "record_id": "ext-1", "kind": "extension", "approval_status": "approved",
        "source_reference": "test-fixture", "duration_days": 2,
        "evidence_references": ["extension-proof"],
    }
    result = run_py08(request([event()], extensions_and_pauses=[extension]), config(
        rule(duration=3, adjustments="add_approved_days")
    ))
    deadline = result_for(result)
    assert deadline.calculated_due_date == date(2026, 11, 15)
    assert "extension-proof" in deadline.evidence_references


def test_approved_pause_interval_extends_due_date_by_paused_days():
    pause = {
        "record_id": "pause-1", "kind": "pause", "approval_status": "approved",
        "source_reference": "test-fixture", "start_date": "2026-11-11",
        "end_date": "2026-11-12", "evidence_references": ["pause-proof"],
    }
    result = run_py08(request([event()], extensions_and_pauses=[pause]), config(
        rule(duration=5, adjustments="pause_approved_intervals")
    ))
    deadline = result_for(result)
    assert deadline.calculated_due_date == date(2026, 11, 17)
    assert "pause-proof" in deadline.evidence_references


def test_pending_extension_makes_adjusted_deadline_unknown():
    extension = {
        "record_id": "ext-pending", "kind": "extension", "approval_status": "pending",
        "source_reference": "test-fixture", "duration_days": 2,
    }
    result = run_py08(request([event()], extensions_and_pauses=[extension]), config(
        rule(adjustments="add_approved_days")
    ))
    assert result_for(result).status == DeadlineStatus.UNKNOWN
    assert result_for(result).calculated_due_date is None


def test_approaching_status_requires_configured_threshold():
    result = run_py08(request([event()]), config(rule(duration=3), approaching=3))
    assert result_for(result).status == DeadlineStatus.APPROACHING
    assert "deadline_approaching" in result.compliance_risk_flags


def test_due_status_on_assessment_date():
    result = run_py08(request([event()], assessment_timestamp="2026-11-13T00:00:00+00:00"),
                      config(rule(duration=3)))
    assert result_for(result).status == DeadlineStatus.DUE
    assert result_for(result).days_remaining == 0


def test_overdue_status_is_a_risk_not_a_legal_determination():
    result = run_py08(request([event()], assessment_timestamp="2026-11-14T00:00:00+00:00"),
                      config(rule(duration=3)))
    deadline = result_for(result)
    assert deadline.status == DeadlineStatus.OVERDUE
    assert deadline.days_overdue == 1
    assert result.overall_assessment_status == AssessmentStatus.RISK
    assert result.is_legal_determination is False


def test_rule_effective_date_selection_uses_configured_event_basis():
    date_rule = rule(effective_from="2026-11-11", effective_basis=EventType.SERVICE_DATE)
    not_yet_effective = run_py08(request([
        event(), event(kind=EventType.SERVICE_DATE, day="2026-11-10")
    ]), config(date_rule))
    assert result_for(not_yet_effective).status == DeadlineStatus.NOT_APPLICABLE
    assert not_yet_effective.overall_assessment_status == AssessmentStatus.UNKNOWN

    applicable = run_py08(request([
        event(), event(kind=EventType.SERVICE_DATE, day="2026-11-12")
    ]), config(date_rule))
    assert result_for(applicable).status == DeadlineStatus.ON_TRACK


def test_applicability_window_is_selected_by_its_configured_event():
    configured = rule(
        applicability_event=EventType.SERVICE_DATE,
        applicability_from="2026-11-11",
        applicability_to="2026-11-30",
    )
    outside = run_py08(request([
        event(), event(kind=EventType.SERVICE_DATE, day="2026-11-10")
    ]), config(configured))
    assert result_for(outside).status == DeadlineStatus.NOT_APPLICABLE

    inside = run_py08(request([
        event(), event(kind=EventType.SERVICE_DATE, day="2026-11-11")
    ]), config(configured))
    assert result_for(inside).status == DeadlineStatus.ON_TRACK


def test_disabled_or_unapproved_rules_are_ignored():
    for values in ({"enabled": False}, {"approval_status": "pending_approval"}):
        rule_config = rule()
        rule_config.update(values)
        result = run_py08(request([event()]), config(rule_config))
        assert result.overall_assessment_status == AssessmentStatus.UNKNOWN
        assert result.deadline_results[0].rule_id is None
        assert "unapproved_or_disabled_rules_ignored" in result.review_reason_codes


def test_multiple_deadlines_are_evaluated_independently():
    second = rule(
        duration=5, rule_id="TEST-DEADLINE-2", basis=EventType.SERVICE_DATE,
        required=[EventType.IDR_SUBMISSION_DATE],
    )
    result = run_py08(request([
        event(), event(kind=EventType.SERVICE_DATE, day="2026-11-09"),
        event(kind=EventType.IDR_SUBMISSION_DATE, day="2026-11-10"),
    ]), config(rule(), second))
    assert len([r for r in result.deadline_results if r.rule_id]) == 2
    assert result_for(result).calculated_due_date == date(2026, 11, 13)
    assert result_for(result, "TEST-DEADLINE-2").calculated_due_date == date(2026, 11, 14)


def test_repeated_execution_is_deterministic_for_same_input_and_rule_version():
    payload = request([event()])
    rule_config = config(rule())
    first = run_py08(deepcopy(payload), deepcopy(rule_config))
    second = run_py08(deepcopy(payload), deepcopy(rule_config))
    assert decision_fields(first) == decision_fields(second)


def test_human_review_is_required_for_unknown_and_can_be_configured_for_valid_result():
    assert run_py08(request()).human_review_required is True
    passed = run_py08(request([event()]), config(rule(human_review=False)))
    assert passed.overall_assessment_status == AssessmentStatus.ON_TRACK
    assert passed.human_review_required is False


def test_validation_and_execution_errors_are_structured_and_generic(monkeypatch):
    invalid = run_py08({"dispute_id": "", "sensitive": "secret-value"})
    assert invalid.validation_errors
    assert "secret-value" not in str(invalid.model_dump())

    from app.modules.payer_preidr.agents.py08_deadline_compliance import graph

    def fail(*_args, **_kwargs):
        raise RuntimeError("do not expose internal details")

    monkeypatch.setattr(graph, "_evaluate_rule", fail)
    failed = run_py08(request([event()]), config(rule()))
    assert failed.review_reason_codes == ["execution_error"]
    assert "internal details" not in str(failed.model_dump())


def test_production_deadline_registry_is_empty():
    assert PRODUCTION_DEADLINE_RULES == ()
    assert default_config().rules == []
    assert DeadlineRuleConfig().rules == []


def test_approved_production_rule_requires_source_and_governance_metadata():
    data = rule(fixture_only=False)
    data.update({"owner": "business-owner", "approver": "legal-approver"})
    with pytest.raises(ValidationError):
        DeadlineRule.model_validate(data)


def test_timezone_boundary_converts_event_timestamp_before_using_its_date():
    timestamp_event = {
        "event_type": EventType.OPEN_NEGOTIATION_START_DATE,
        "event_timestamp": "2026-11-10T00:30:00+00:00",
        "timezone_name": "America/Los_Angeles",
        "availability": "available",
        "source_reference": "test-fixture",
        "observed_at": "2026-11-10T01:00:00+00:00",
    }
    result = run_py08(request([timestamp_event], assessment_timestamp="2026-11-09T23:30:00-08:00"),
                      config(rule(duration=1, start="include")))
    deadline = result_for(result)
    assert deadline.trigger_date == date(2026, 11, 9)
    assert deadline.calculated_due_date == date(2026, 11, 9)
    assert deadline.status == DeadlineStatus.DUE


def test_naive_datetimes_are_rejected():
    with pytest.raises(ValidationError):
        DeadlineAssessmentRequest.model_validate({
            "dispute_id": "D", "assessment_timestamp": datetime(2026, 11, 10),
        })
    with pytest.raises(ValidationError):
        DateEvent.model_validate({
            "event_type": "service_date", "event_timestamp": "2026-11-10T10:00:00",
            "availability": EventAvailability.AVAILABLE,
        })


def test_incompatible_business_calendar_returns_unknown():
    result = run_py08(request([event()]), config(
        rule(mode="business_days", holiday_ref="missing-calendar"), holidays={}
    ))
    assert result_for(result).status == DeadlineStatus.UNKNOWN
    assert "holiday_calendar_unavailable" in result_for(result).review_reason_codes
