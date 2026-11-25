"""Artificial governance/calendar evidence only; no legal timing periods."""
from dataclasses import replace
from datetime import date, datetime, timezone
from hashlib import sha256

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.agents.py08_deadline_compliance import run_py08
from app.modules.payer_preidr.agents.py08_deadline_compliance import governance_service as governed
from app.modules.payer_preidr.agents.py08_deadline_compliance.governance_schemas import (
    ArchivedSourceEvidence, CalendarDefinition, CalendarRegistry, DeadlineEvaluationSnapshot,
    DeadlineRuleBundle, DeadlineRuleRegistry, DeadlineScope, GovernanceState,
    SourceReference, restore_snapshot, snapshot_digest, snapshot_json,
)
from app.modules.payer_preidr.agents.py08_deadline_compliance.schemas import DeadlineAssessmentResponse, EventType
from test_py08_deadline_compliance import request, event, rule, config


NOW = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
OWNER, APPROVER, REVIEWER = "synthetic-owner", "synthetic-approver", "synthetic-source-reviewer"
APPROVED = datetime(2026, 1, 3, tzinfo=timezone.utc)
REVIEW_DUE = datetime(2027, 1, 1, tzinfo=timezone.utc)


def source(name):
    return SourceReference(source_url=f"https://synthetic.invalid/{name}",
        source_sha256=sha256(f"synthetic {name} evidence".encode()).hexdigest(),
        pinpoint="synthetic arithmetic only", publication_date=date(2026, 1, 1))


def approval(**changes):
    return dict(version="v1", state="APPROVED", owner_reference=OWNER,
                approver_reference=APPROVER, approval_reference="synthetic-approval",
                approved_at=APPROVED, review_due_at=REVIEW_DUE, **changes)


def environment(*, mode="calendar_days", bundle_changes=None, calendar_changes=None, rule_changes=None):
    rule_source, calendar_source = source("rule"), source("calendar")
    body = rule(mode=mode, effective_from="2026-01-01", effective_basis=EventType.SERVICE_DATE,
                holiday_ref="synthetic-calendar" if mode == "business_days" else None, human_review=False)
    body.update(source_reference=str(rule_source.source_url), source_pinpoint=rule_source.pinpoint,
                owner=OWNER, approver=APPROVER)
    body.update(rule_changes or {})
    frozen = governed.freeze_deadline_rule(body, rule_source,
        calendar_id="synthetic-calendar" if mode == "business_days" else None,
        calendar_version="v1" if mode == "business_days" else None)
    data = dict(**approval(), bundle_id="synthetic-deadlines", jurisdiction="CA",
                scope=DeadlineScope(description="synthetic plan", constraints=(
                    {"field": "plan_context.market", "accepted_values": ("synthetic-plan",)},)),
                applicability_event="service_date", effective_from=date(2026, 1, 1),
                governing_timezone="America/Los_Angeles", rules=(frozen,))
    data.update(bundle_changes or {})
    bundle = DeadlineRuleBundle(**data)
    data = dict(**approval(), calendar_id="synthetic-calendar", timezone_name="America/Los_Angeles",
                jurisdiction="CA", coverage_start=date(2026, 1, 1), coverage_end=date(2026, 12, 31),
                weekends=(5, 6), holidays=(), complete=True, provenance=(calendar_source,))
    data.update(calendar_changes or {})
    calendar = CalendarDefinition(**data)
    evidence = tuple(ArchivedSourceEvidence(source_url=s.source_url, content_sha256=s.source_sha256,
        available=True, retrieved_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        reviewed_at=datetime(2026, 1, 2, tzinfo=timezone.utc), reviewed_by_reference=REVIEWER)
        for s in (rule_source, calendar_source))
    context = governed.TrustedDeadlineContext(evaluation_at=NOW,
        authorized_approver_references=frozenset({APPROVER}),
        authorized_source_reviewer_references=frozenset({REVIEWER}),
        released_bundle_digests=frozenset({bundle.digest}), released_calendar_digests=frozenset({calendar.digest}),
        source_evidence=evidence, allow_test_fixtures=True)
    payload = request([event(), event(kind=EventType.SERVICE_DATE, day="2026-11-09")],
        jurisdiction_context={"state": "CA"}, plan_context={"market": "synthetic-plan"})
    return payload, bundle, calendar, context


def run(env, *, context=None, bundles=None, calendars=None):
    payload, bundle, calendar, original = env
    return governed.run_governed_py08(payload, context=context or original,
        registry=DeadlineRuleRegistry(bundles=tuple(bundles) if bundles is not None else (bundle,)),
        calendars=CalendarRegistry(calendars=tuple(calendars) if calendars is not None else (calendar,)))


def assert_blocked(result, code):
    assert result.assessment.overall_assessment_status in {"UNKNOWN", "CONFLICT"}
    assert result.human_review_required
    assert all(row.calculated_due_date is None for row in result.assessment.deadline_results)
    assert code in {finding.code for finding in result.audit.findings}


@pytest.mark.parametrize("mode", ["calendar_days", "business_days"])
def test_selected_bundle_reuses_existing_math_and_has_immutable_audit(mode):
    result = run(environment(mode=mode))
    assert result.audit.selection_status == "SELECTED"
    assert result.assessment.deadline_results[0].calculated_due_date == date(2026, 11, 13)
    assert result.assessment.assessment_timestamp == NOW.astimezone(governed.ZoneInfo("America/Los_Angeles"))
    assert bool(result.audit.calendar_snapshots) == (mode == "business_days")
    assert result.audit.selected_bundle_digest
    assert DeadlineAssessmentResponse.model_validate(result.assessment.model_dump()) == result.assessment
    assert snapshot_digest(restore_snapshot(result.audit.result_snapshot)) == result.audit.result_digest


@pytest.mark.parametrize("field", ["authorized_approver_references", "released_bundle_digests",
                                  "authorized_source_reviewer_references", "source_evidence"])
def test_approval_metadata_alone_cannot_authorize_execution(field):
    env = environment()
    empty = () if field == "source_evidence" else frozenset()
    result = run(env, context=replace(env[3], **{field: empty}))
    assert result.audit.selection_status == "UNKNOWN" and result.human_review_required
    assert result.assessment.deadline_results[0].calculated_due_date is None


@pytest.mark.parametrize("state", ["DRAFT", "PENDING_APPROVAL", "RETIRED"])
def test_nonapproved_bundle_states_never_execute(state):
    assert_blocked(run(environment(bundle_changes={"state": state})), "bundle_not_approved_or_released")


@pytest.mark.parametrize("changes,code", [
    ({"approved_at": datetime(2026, 12, 1, tzinfo=timezone.utc)}, "approval_missing_or_future"),
    ({"review_due_at": datetime(2026, 11, 1, tzinfo=timezone.utc)}, "review_expired"),
])
def test_approval_time_and_review_window_are_enforced(changes, code):
    assert_blocked(run(environment(bundle_changes=changes)), code)


@pytest.mark.parametrize("field,value", [("available", False), ("content_sha256", "0" * 64),
    ("reviewed_by_reference", "untrusted"), ("reviewed_at", datetime(2026, 12, 1, tzinfo=timezone.utc)),
    ("source_url", "https://synthetic.invalid/unrelated")])
def test_exact_source_hash_identity_and_current_review_are_required(field, value):
    env = environment()
    evidence = env[3].source_evidence
    modified = evidence[0].model_dump()
    modified[field] = value
    context = replace(env[3], source_evidence=(ArchivedSourceEvidence(**modified), evidence[1]))
    assert_blocked(run(env, context=context), "rule_source_unverified")


@pytest.mark.parametrize("value", [None, "", {"availability": "conflict"}])
@pytest.mark.parametrize("namespace,key", [("jurisdiction_context", "state"), ("plan_context", "market")])
def test_missing_or_conflicting_scope_facts_fail_closed(value, namespace, key):
    env = environment()
    env[0][namespace] = {key: value}
    assert run(env).audit.selection_status != "SELECTED"


@pytest.mark.parametrize("namespace,key,value", [("jurisdiction_context", "state", "NY"),
                                                ("plan_context", "market", "other")])
def test_known_out_of_scope_bundle_does_not_apply(namespace, key, value):
    env = environment()
    env[0][namespace] = {key: value}
    assert_blocked(run(env), "no_applicable_released_bundle")


def test_missing_controlling_event_cannot_select_effective_version():
    env = environment()
    env[0]["events"] = [event()]
    assert_blocked(run(env), "applicability_unavailable")


@pytest.mark.parametrize("day,selected", [("2025-12-31", False), ("2026-01-01", True),
                                         ("2026-12-31", True), ("2027-01-01", False)])
def test_bundle_effective_interval_boundaries(day, selected):
    env = environment(bundle_changes={"effective_to": date(2026, 12, 31)})
    env[0]["events"][1]["event_date"] = day
    assert (run(env).audit.selection_status == "SELECTED") == selected


def test_ambiguous_applicable_released_bundles_are_conflict_and_pin_is_explicit():
    env = environment()
    other = DeadlineRuleBundle.model_validate({**env[1].model_dump(), "version": "v2"})
    context = replace(env[3], released_bundle_digests=frozenset({env[1].digest, other.digest}))
    assert_blocked(run(env, context=context, bundles=[env[1], other]), "ambiguous_bundle_applicability")
    env[0]["requested_ruleset_version"] = "synthetic-deadlines@v2"
    assert run(env, context=context, bundles=[env[1], other]).audit.selected_bundle_digest == other.digest


def test_uncertain_applicability_cannot_be_ignored_in_favor_of_another_bundle():
    env = environment()
    other = DeadlineRuleBundle.model_validate({**env[1].model_dump(), "version": "v2", "applicability_event": "custom"})
    context = replace(env[3], released_bundle_digests=frozenset({env[1].digest, other.digest}))
    assert_blocked(run(env, context=context, bundles=[env[1], other]), "applicability_unavailable")


@pytest.mark.parametrize("field,value,code", [
    ("complete", False, "calendar_incomplete"),
    ("timezone_name", "UTC", "calendar_timezone_conflict"),
    ("state", "DRAFT", "calendar_unavailable_or_outside_coverage"),
    ("review_due_at", datetime(2026, 11, 1, tzinfo=timezone.utc), "review_expired"),
    ("coverage_end", date(2026, 11, 11), "calendar_coverage_incomplete"),
    ("coverage_start", date(2026, 11, 11), "calendar_unavailable_or_outside_coverage"),
])
def test_calendar_reliability_is_required(field, value, code):
    assert_blocked(run(environment(mode="business_days", calendar_changes={field: value})), code)


def test_calendar_must_be_released_and_its_sources_verified():
    env = environment(mode="business_days")
    assert_blocked(run(env, context=replace(env[3], released_calendar_digests=frozenset())), "calendar_unavailable_or_outside_coverage")
    assert_blocked(run(env, context=replace(env[3], source_evidence=env[3].source_evidence[:1])), "calendar_source_unverified")


def test_calendar_version_conflict_and_missing_exact_version_fail_closed():
    env = environment(mode="business_days")
    other = CalendarDefinition.model_validate({**env[2].model_dump(), "version": "v2"})
    context = replace(env[3], released_calendar_digests=frozenset({env[2].digest, other.digest}))
    assert_blocked(run(env, context=context, calendars=[env[2], other]), "calendar_version_conflict")
    assert_blocked(run(env, context=context, calendars=[other]), "calendar_unavailable_or_outside_coverage")


def test_versioned_holiday_and_weekend_definition_drives_existing_engine():
    result = run(environment(mode="business_days", calendar_changes={"holidays": (date(2026, 11, 11),)}))
    assert result.assessment.deadline_results[0].calculated_due_date == date(2026, 11, 16)
    calendar = restore_snapshot(result.audit.calendar_snapshots[0])
    assert calendar["version"] == "v1" and calendar["holidays"] == (date(2026, 11, 11),)


@pytest.mark.parametrize("instant,status", [("2026-11-13T07:30:00+00:00", "ON_TRACK"),
                                           ("2026-11-13T08:30:00+00:00", "DUE")])
def test_monitoring_uses_explicit_governing_timezone_and_trusted_clock(instant, status):
    env = environment()
    env[0]["assessment_timestamp"] = "2099-01-01T00:00:00Z"
    result = run(env, context=replace(env[3], evaluation_at=datetime.fromisoformat(instant)))
    assert result.assessment.deadline_results[0].status == status
    assert restore_snapshot(result.audit.input_snapshot)["assessment_timestamp"].year == 2099


def test_equivalent_instants_have_identical_governed_results():
    env = environment()
    utc = run(env, context=replace(env[3], evaluation_at=datetime.fromisoformat("2026-11-13T07:30:00+00:00")))
    local = run(env, context=replace(env[3], evaluation_at=datetime.fromisoformat("2026-11-12T23:30:00-08:00")))
    assert utc.audit.result_digest == local.audit.result_digest


def test_timestamp_events_are_normalized_but_explicit_conflicting_dates_require_review():
    env = environment()
    env[0]["events"][0] = event(event_date=None, event_timestamp="2026-11-10T00:30:00Z")
    result = run(env)
    assert result.assessment.deadline_results[0].trigger_date == date(2026, 11, 9)
    env[0]["events"][0]["event_date"] = "2026-11-10"
    assert_blocked(run(env), "event_timezone_conflict")


def test_adjustments_and_calendar_coverage_are_retained_without_ignoring_stage2_safety():
    from test_py08_safety_remediation import pause
    env = environment(mode="business_days", rule_changes={"adjustment_handling": "pause_approved_intervals"})
    item = pause("synthetic-pause", "2026-11-11", "2026-11-12")
    env[0]["extensions_and_pauses"] = [item, item]
    result = run(env)
    assert result.assessment.deadline_results[0].calculated_due_date == date(2026, 11, 17)
    assert len(restore_snapshot(result.audit.input_snapshot)["extensions_and_pauses"]) == 2


def test_fixture_gate_cannot_be_enabled_by_request_metadata():
    env = environment()
    env[0]["plan_context"]["allow_test_fixtures"] = True
    assert_blocked(run(env, context=replace(env[3], allow_test_fixtures=False)), "fixture_execution_denied")


def test_frozen_records_and_returned_copies_preserve_original_evaluation():
    env = environment()
    result = run(env)
    original = result.audit.result_digest
    env[0]["events"][0]["event_date"] = "2099-01-01"
    result.assessment.deadline_results.clear()
    env[1].rules[0].rule.duration_days = 999
    assert result.audit.result_digest == original and result.assessment.deadline_results
    assert env[1].rules[0].rule.duration_days == 3
    with pytest.raises(ValidationError):
        result.audit.selection_status = "CONFLICT"


@pytest.mark.parametrize("field", ["input", "normalized_input", "registry", "calendar_registry", "policy", "selected_bundle", "result"])
def test_snapshot_checksum_tampering_is_rejected(field):
    data = run(environment()).audit.model_dump()
    data[f"{field}_digest"] = "0" * 64
    with pytest.raises(ValidationError):
        DeadlineEvaluationSnapshot(**data)


def test_governance_is_additive_and_production_registries_remain_empty():
    payload, bundle, _, context = environment()
    before = run_py08(payload).model_dump()
    run((payload, bundle, environment()[2], context))
    assert run_py08(payload).model_dump() == before
    assert run_py08(payload).overall_assessment_status == "UNKNOWN"
    assert governed.PRODUCTION_DEADLINE_REGISTRY.bundles == ()
    assert governed.PRODUCTION_CALENDAR_REGISTRY.calendars == ()


def test_empty_registry_and_unknown_requested_version_are_unknown():
    env = environment()
    assert governed.run_governed_py08(env[0], context=env[3]).assessment.overall_assessment_status == "UNKNOWN"
    env[0]["requested_ruleset_version"] = "missing@v9"
    assert_blocked(run(env), "no_applicable_released_bundle")


@pytest.mark.parametrize("changes", [{"weekends": tuple(range(7))}, {"timezone_name": "not/a-zone"},
    {"coverage_end": date(2025, 1, 1)}, {"holidays": (date(2027, 1, 1),)},
    {"weekends": (5, 5)}, {"holidays": (date(2026, 1, 1), date(2026, 1, 1))}])
def test_invalid_calendar_shapes_are_rejected(changes):
    with pytest.raises(ValidationError):
        environment(calendar_changes=changes)


def test_invalid_scope_sources_and_rule_integrity_are_rejected():
    with pytest.raises(ValidationError):
        DeadlineScope(description="ambiguous", universal=True, constraints=({"field": "plan_context.market", "accepted_values": ("x",)},))
    with pytest.raises(ValidationError):
        SourceReference(source_url="https://user:password@synthetic.invalid/x", source_sha256="0"*64,
                        pinpoint="synthetic", publication_date=date(2026, 1, 1))
    env = environment()
    with pytest.raises(ValidationError):
        governed.freeze_deadline_rule(env[1].rules[0].rule, source("different"))


def test_duplicate_registry_versions_and_inconsistent_rule_versions_rejected():
    env = environment()
    with pytest.raises(ValidationError):
        DeadlineRuleRegistry(bundles=(env[1], env[1]))
    with pytest.raises(ValidationError):
        CalendarRegistry(calendars=(env[2], env[2]))
    changed = environment(rule_changes={"duration_days": 9}, bundle_changes={"version": "v2"})[1]
    with pytest.raises(ValidationError):
        DeadlineRuleRegistry(bundles=(env[1], changed))


def test_authenticated_lifecycle_retains_history_and_never_reactivates_retired_versions():
    env = environment()
    approved = env[1]
    draft = DeadlineRuleBundle.model_validate({**approved.model_dump(), "state": "DRAFT"})
    registry = governed.register_deadline_bundle(DeadlineRuleRegistry(), draft, registry_version="r1",
        authenticated_subject=OWNER, recorded_at=NOW)
    pending = DeadlineRuleBundle.model_validate({**approved.model_dump(), "state": "PENDING_APPROVAL"})
    registry = governed.transition_deadline_bundle(registry, pending, registry_version="r2",
        authenticated_subject=OWNER, recorded_at=NOW)
    with pytest.raises(PermissionError):
        governed.transition_deadline_bundle(registry, approved, registry_version="r3", authenticated_subject=OWNER, recorded_at=NOW)
    registry = governed.transition_deadline_bundle(registry, approved, registry_version="r3", authenticated_subject=APPROVER,
        authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)
    retired = DeadlineRuleBundle.model_validate({**approved.model_dump(), "state": "RETIRED"})
    retired_registry = governed.transition_deadline_bundle(registry, retired, registry_version="r4", authenticated_subject=APPROVER,
        authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)
    assert registry.bundles[0].state == "APPROVED" and retired_registry.bundles[0].state == "RETIRED"
    assert len(retired_registry.history) == 4
    assert restore_snapshot(retired_registry.history[-1].before_snapshot)["state"] == "APPROVED"
    with pytest.raises(ValueError):
        governed.transition_deadline_bundle(retired_registry, approved, registry_version="r5", authenticated_subject=APPROVER,
            authorized_approver_references=frozenset({APPROVER}), recorded_at=NOW)


def test_lifecycle_rejects_criteria_changes_under_existing_version():
    env = environment(bundle_changes={"state": "DRAFT"})
    registry = DeadlineRuleRegistry(bundles=(env[1],))
    changed = environment(rule_changes={"duration_days": 9}, bundle_changes={"state": "PENDING_APPROVAL"})[1]
    with pytest.raises(ValueError):
        governed.transition_deadline_bundle(registry, changed, registry_version="r2", authenticated_subject=OWNER, recorded_at=NOW)


def test_trusted_context_is_not_a_request_body_and_clock_must_be_aware():
    with pytest.raises(TypeError):
        governed.run_governed_py08(request(), context={"evaluation_at": NOW})
    with pytest.raises(ValueError):
        governed.TrustedDeadlineContext(evaluation_at=NOW.replace(tzinfo=None))


def test_conflicting_archive_availability_does_not_allow_positive_evidence_to_win():
    env = environment()
    original = env[3].source_evidence[0]
    revoked = ArchivedSourceEvidence.model_validate({**original.model_dump(), "available": False})
    assert_blocked(run(env, context=replace(env[3], source_evidence=(*env[3].source_evidence, revoked))), "rule_source_unverified")


@pytest.mark.parametrize("namespace,key,code", [("plan_context", "market", "scope_fact_conflict"),
    ("jurisdiction_context", "state", "jurisdiction_conflict")])
def test_explicit_scope_conflicts_remain_conflicts(namespace, key, code):
    env = environment()
    env[0][namespace][key] = {"availability": "conflict"}
    result = run(env)
    assert_blocked(result, code)
    assert result.audit.selection_status == "CONFLICT"


@pytest.mark.parametrize("weekends", [(True,), ("5",), (7,)])
def test_calendar_weekdays_cannot_be_coerced_from_unreliable_data(weekends):
    with pytest.raises(ValidationError):
        environment(calendar_changes={"weekends": weekends})


@pytest.mark.parametrize("changes", [{"approver_reference": None}, {"approval_reference": None},
    {"approved_at": None}, {"review_due_at": None}, {"approved_at": datetime(2025, 1, 1, tzinfo=timezone.utc)},
    {"approved_at": datetime(2026, 1, 3)}, {"governing_timezone": "not/a-zone"},
    {"effective_to": date(2025, 1, 1)}])
def test_incomplete_or_incoherent_approved_bundle_is_rejected(changes):
    with pytest.raises(ValidationError):
        environment(bundle_changes=changes)


def test_nonfixture_rule_still_requires_all_trusted_bindings():
    env = environment(rule_changes={"fixture_only": False})
    result = run(env, context=replace(env[3], allow_test_fixtures=False))
    assert result.audit.selection_status == "SELECTED"
    assert_blocked(run(env, context=replace(env[3], released_bundle_digests=frozenset())), "bundle_not_approved_or_released")


def test_calendar_covers_trigger_and_full_adjusted_interval():
    env = environment(mode="business_days", calendar_changes={"coverage_start": date(2026, 11, 10)})
    env[0]["events"][0]["event_date"] = "2026-11-09"
    assert_blocked(run(env), "calendar_coverage_incomplete")
    from test_py08_safety_remediation import pause
    env = environment(mode="business_days", rule_changes={"adjustment_handling": "pause_approved_intervals"},
                      calendar_changes={"coverage_end": date(2026, 11, 20)})
    env[0]["extensions_and_pauses"] = [pause("synthetic", "2026-11-11", "2026-11-30")]
    assert_blocked(run(env), "calendar_coverage_incomplete")


def test_irrelevant_future_pause_does_not_require_future_calendar_coverage():
    from test_py08_safety_remediation import pause
    env = environment(mode="business_days", rule_changes={"adjustment_handling": "pause_approved_intervals"})
    env[0]["extensions_and_pauses"] = [pause("future", "2099-01-01", "2099-01-02", "pending")]
    assert run(env).audit.selection_status == "SELECTED"


def test_calendar_bindings_support_different_weekends_without_changing_legacy_config():
    env = environment(mode="business_days")
    other_calendar = CalendarDefinition.model_validate({**env[2].model_dump(), "calendar_id": "synthetic-everyday", "weekends": ()})
    body = env[1].rules[0].rule.model_dump()
    body.update(rule_id="OTHER-SYNTHETIC", holiday_calendar_reference=other_calendar.calendar_id)
    other_rule = governed.freeze_deadline_rule(body, source("rule"), calendar_id=other_calendar.calendar_id, calendar_version="v1")
    bundle = DeadlineRuleBundle.model_validate({**env[1].model_dump(), "rules": (*env[1].rules, other_rule)})
    context = replace(env[3], released_bundle_digests=frozenset({bundle.digest}),
        released_calendar_digests=frozenset({env[2].digest, other_calendar.digest}))
    env[0]["events"][0]["event_date"] = "2026-11-13"
    result = run(env, context=context, bundles=[bundle], calendars=[env[2], other_calendar])
    assert [row.calculated_due_date for row in result.assessment.deadline_results] == [date(2026, 11, 18), date(2026, 11, 16)]
    assert len(result.audit.calendar_snapshots) == 2


@pytest.mark.parametrize("target", ["normalized_input", "result"])
def test_rehashed_snapshot_cannot_change_case_identity(target):
    data = run(environment()).audit.model_dump()
    payload = restore_snapshot(data[f"{target}_snapshot"])
    payload["dispute_id"] = "another-synthetic-case"
    data[f"{target}_snapshot"], data[f"{target}_digest"] = snapshot_json(payload), snapshot_digest(payload)
    with pytest.raises(ValidationError):
        DeadlineEvaluationSnapshot(**data)


def test_evaluation_snapshot_binds_calendar_and_release_manifest():
    data = run(environment(mode="business_days")).audit.model_dump()
    data["calendar_snapshots"], data["calendar_digests"] = (), ()
    with pytest.raises(ValidationError):
        DeadlineEvaluationSnapshot(**data)
    data = run(environment()).audit.model_dump()
    policy = restore_snapshot(data["policy_snapshot"])
    policy["released_bundle_digests"] = frozenset()
    data["policy_snapshot"], data["policy_digest"] = snapshot_json(policy), snapshot_digest(policy)
    with pytest.raises(ValidationError):
        DeadlineEvaluationSnapshot(**data)


@pytest.mark.parametrize("function", ["_evaluate_rule", "aggregate_results"])
def test_calculation_failures_are_audited_and_do_not_expose_private_errors(monkeypatch, function):
    def fail(*args):
        raise RuntimeError("private-synthetic-details")
    monkeypatch.setattr(governed.service, function, fail)
    result = run(environment())
    assert_blocked(result, "deadline_calculation_failed")
    assert "private-synthetic-details" not in str(result.audit.model_dump())


def test_public_opt_in_entrypoint_returns_unchanged_response_contract():
    from app.modules.payer_preidr.agents.py08_deadline_compliance import run_governed_py08
    env = environment()
    result = run_governed_py08(env[0], context=env[3], registry=DeadlineRuleRegistry(bundles=(env[1],)))
    assert result.audit.selection_status == "SELECTED"
    assert isinstance(result.assessment, DeadlineAssessmentResponse)


def test_calendar_snapshots_are_immutable_and_checksum_verified():
    result = run(environment(mode="business_days"))
    data = result.audit.model_dump()
    data["calendar_digests"] = ("0"*64,)
    with pytest.raises(ValidationError):
        DeadlineEvaluationSnapshot(**data)
    with pytest.raises(ValidationError):
        environment()[2].holidays = (date(2026, 11, 11),)


def test_registration_cannot_impersonate_owner_or_approver():
    env = environment()
    for state in ("DRAFT", "APPROVED"):
        bundle = DeadlineRuleBundle.model_validate({**env[1].model_dump(), "state": state})
        with pytest.raises(PermissionError):
            governed.register_deadline_bundle(DeadlineRuleRegistry(), bundle, registry_version="r1",
                authenticated_subject="untrusted", recorded_at=NOW)
