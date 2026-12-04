from copy import deepcopy

import pytest
from pydantic import ValidationError

from backend.app.modules.payer_preidr.agents.py11_batching import (
    AssessmentStatus,
    BatchingRule,
    FactAvailability,
    FactValue,
    LineItem,
    run_py11,
)
from backend.app.modules.payer_preidr.agents.py11_batching.rules import PRODUCTION_BATCHING_RULES, default_config


def fact(value=None, availability="available", refs=None):
    data = {"availability": availability}
    if availability == "available":
        data["value"] = value
    if refs:
        data["evidence_references"] = refs
    return data


def item(line_id, *, encounter="E-1", code="CPT-A", provider="__AUTO__", specialty="CARD",
         service_date="2026-10-01", claim_ref=None, sources=None, **overrides):
    if provider == "__AUTO__":
        provider = f"NPI-{line_id}"
    payload = {
        "line_item_id": line_id,
        "encounter_id": fact(encounter, "missing" if encounter is None else "available", ["enc-" + line_id]),
        "service_code": fact(code, "missing" if code is None else "available", ["code-" + line_id]),
        "provider_id": fact(provider, "missing" if provider is None else "available", ["provider-" + line_id]),
        "specialty": fact(specialty, "missing" if specialty is None else "available", ["spec-" + line_id]),
        "service_date": fact(service_date, "missing" if service_date is None else "available", ["date-" + line_id]),
        "claim_reference": fact(claim_ref or f"CLAIM-{line_id}"),
        "source_references": sources or [f"source-{line_id}"],
    }
    payload.update(overrides)
    return payload


def request(items, **overrides):
    payload = {
        "dispute_id": "DISP-11",
        "assessment_id": "00000000-0000-0000-0000-000000000011",
        "correlation_id": "corr-11",
        "assessment_timestamp": "2026-11-10T12:00:00+00:00",
        "line_items": items,
    }
    payload.update(overrides)
    return payload


def rule(*, criteria=None, rule_id="TEST-BATCH", min_count=2, max_count=10,
         duplicate_handling="flag_only", overflow="leave_overflow_unassigned",
         conflict_handling="exclude_conflicting_items", review=False,
         fixture_only=True, enabled=True, approval="approved", **other):
    return {
        "rule_id": rule_id,
        "name": "Artificial test batching rule",
        "description": "Arithmetic/compatibility fixture only; not a legal batching standard.",
        "rule_version": "fixture-v1",
        "approval_status": approval,
        "enabled": enabled,
        "fixture_only": fixture_only,
        "source_reference": "test-fixture://no-legal-source",
        "source_pinpoint": "test only",
        "effective_from": "2020-01-01",
        "applicability_date_basis": "assessment_date",
        "grouping_criteria": criteria or [
            {"field": "encounter_id", "mode": "must_match"},
            {"field": "service_code", "mode": "must_match"},
        ],
        "min_line_count": min_count,
        "max_line_count": max_count,
        "overflow_handling": overflow,
        "duplicate_handling": duplicate_handling,
        "conflict_handling": conflict_handling,
        "review_on_confirmed_duplicates": True,
        "review_on_potential_duplicates": True,
        "human_review_required": review,
        **other,
    }


def config(*rules, allow_test_fixtures=True):
    return {
        "ruleset_version": "py11-fixture-ruleset",
        "rules": list(rules),
        "allow_test_fixtures": allow_test_fixtures,
        "software_version": "test",
    }


def group_ids(result):
    return [set(group.included_line_item_ids) for group in result.proposed_groups]


def decision_fields(response):
    data = response.model_dump(mode="json")
    data.pop("assessment_timestamp")
    return data


def test_empty_production_registry_returns_unknown_and_no_groups():
    result = run_py11(request([item("a"), item("b")]))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert result.proposed_groups == []
    assert {row.line_item_id for row in result.unassigned_line_items} == {"a", "b"}
    assert result.is_submission_authorization is False


def test_test_only_approved_rule_is_applied_and_traceable():
    result = run_py11(request([item("a"), item("b")]), config(rule()))
    assert result.applied_rules[0].rule_id == "TEST-BATCH"
    assert result.applied_rules[0].rule_version == "fixture-v1"
    assert result.proposed_groups


@pytest.mark.parametrize("enabled,approval", [(False, "approved"), (True, "pending_approval"), (True, "draft")])
def test_disabled_and_unapproved_rules_are_ignored(enabled, approval):
    result = run_py11(request([item("a"), item("b")]), config(rule(enabled=enabled, approval=approval)))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert result.proposed_groups == []
    assert "unapproved_or_disabled_rules_ignored" in result.human_review_reasons


def test_fixture_rule_requires_explicit_test_gate():
    result = run_py11(request([item("a"), item("b")]), config(rule(), allow_test_fixtures=False))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert result.applied_rules == []


def test_compatible_items_are_grouped_with_compatibility_trace():
    result = run_py11(request([item("b"), item("a")]), config(rule()))
    assert result.overall_status == AssessmentStatus.PASS
    assert group_ids(result) == [{"a", "b"}]
    group = result.proposed_groups[0]
    assert group.grouping_rationale
    assert all(check.status.value == "PASS" for check in group.compatibility_results)
    assert group.line_count_validation.actual_count == 2


def test_incompatible_encounters_are_separated_and_explained():
    result = run_py11(request([item("a", encounter="E-1"), item("b", encounter="E-2")]),
                      config(rule(min_count=1)))
    assert len(result.proposed_groups) == 2
    assert any(row.field.value == "encounter_id" for row in result.incompatibility_findings)


def test_missing_encounter_id_is_not_inferred_and_item_remains_unassigned():
    result = run_py11(request([item("a", encounter=None), item("b")]), config(rule()))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    row = next(row for row in result.unassigned_line_items if row.line_item_id == "a")
    assert row.status.value == "UNKNOWN"
    assert "encounter_id" in row.explanation


def test_conflicting_encounter_fact_is_reported_as_conflict():
    broken = item("a")
    broken["encounter_id"] = fact(availability="conflict", refs=["enc-source-a", "enc-source-b"])
    result = run_py11(request([broken, item("b")]), config(rule()))
    assert result.overall_status == AssessmentStatus.CONFLICT
    assert any(conflict.field and conflict.field.value == "encounter_id" for conflict in result.conflict_findings)


def test_configured_compatible_service_code_group_is_supported():
    criteria = [
        {"field": "encounter_id", "mode": "must_match"},
        {"field": "service_code", "mode": "allowed_group", "allowed_value_groups": [["A", "B"]]},
    ]
    result = run_py11(request([item("a", code="A"), item("b", code="B")]), config(rule(criteria=criteria)))
    assert group_ids(result) == [{"a", "b"}]


def test_incompatible_codes_are_not_grouped_together():
    criteria = [
        {"field": "encounter_id", "mode": "must_match"},
        {"field": "service_code", "mode": "must_match"},
    ]
    result = run_py11(request([item("a", code="A"), item("b", code="B")]),
                      config(rule(criteria=criteria, min_count=1)))
    assert group_ids(result) == [{"a"}, {"b"}]
    assert any(row.field.value == "service_code" for row in result.incompatibility_findings)


def test_missing_service_code_returns_unknown():
    result = run_py11(request([item("a", code=None), item("b")]), config(rule()))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert "a.service_code" in result.missing_information


def test_provider_and_specialty_compatibility_criteria():
    provider_rule = rule(criteria=[{"field": "provider_id", "mode": "must_match"}], min_count=1)
    provider_result = run_py11(request([item("a", provider="P1"), item("b", provider="P2")]),
                                config(provider_rule))
    assert len(provider_result.proposed_groups) == 2
    assert any(row.field.value == "provider_id" for row in provider_result.incompatibility_findings)

    specialty_rule = rule(criteria=[{"field": "specialty", "mode": "must_match"}], min_count=1)
    specialty_result = run_py11(request([item("a", specialty="CARD"), item("b", specialty="ORTHO")]),
                                config(specialty_rule))
    assert len(specialty_result.proposed_groups) == 2
    assert any(row.field.value == "specialty" for row in specialty_result.incompatibility_findings)


@pytest.mark.parametrize("field", ["provider_id", "specialty"])
def test_missing_provider_or_specialty_information_requires_review(field):
    row = item("a", provider=None) if field == "provider_id" else item("a", specialty=None)
    result = run_py11(request([row, item("b")]), config(rule(criteria=[{"field": field, "mode": "must_match"}])))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert any(f"a.{field}" in value for value in result.missing_information)


def test_minimum_line_count_is_validated_and_items_stay_visible():
    result = run_py11(request([item("a")]), config(rule(min_count=2)))
    assert result.overall_status == AssessmentStatus.FAIL
    assert result.proposed_groups == []
    assert result.unassigned_line_items[0].reason_code == "minimum_line_count_not_met"


def test_maximum_line_count_leaves_overflow_visible():
    result = run_py11(request([item("a"), item("b"), item("c")]), config(rule(min_count=2, max_count=2)))
    assert len(result.proposed_groups) == 1
    assert len(result.proposed_groups[0].included_line_item_ids) == 2
    assert result.unassigned_line_items[0].reason_code == "maximum_line_count_exceeded"


def test_split_overflow_rebalances_groups_to_respect_minimum():
    result = run_py11(request([item("a"), item("b"), item("c"), item("d")]),
                      config(rule(min_count=2, max_count=3, overflow="split_groups")))
    assert sorted(len(group) for group in group_ids(result)) == [2, 2]
    assert result.unassigned_line_items == []


def test_exact_duplicates_are_detected_and_configured_duplicate_is_excluded():
    result = run_py11(request([
        item("a", provider="P1", claim_ref="CLAIM-SAME"),
        item("b", provider="P1", claim_ref="CLAIM-SAME"),
    ]), config(rule(duplicate_handling="exclude_confirmed", min_count=1)))
    assert any(row.duplicate_type == "CONFIRMED" for row in result.duplicate_findings)
    assert any(row.reason_code == "confirmed_duplicate_excluded" for row in result.unassigned_line_items)


def test_potential_duplicates_are_distinguished_and_flagged_for_review():
    result = run_py11(request([
        item("a", encounter="E-1", code="C1", provider="P1", service_date="2026-10-01"),
        item("b", encounter="E-2", code="C1", provider="P1", service_date="2026-10-01"),
    ]), config(rule(criteria=[{"field": "encounter_id", "mode": "must_match"}], min_count=1)))
    assert any(row.duplicate_type == "POTENTIAL" for row in result.duplicate_findings)
    assert result.overall_status == AssessmentStatus.NEEDS_REVIEW


def test_repeated_source_references_are_reported():
    result = run_py11(request([item("a", sources=["same-source"]), item("b", sources=["same-source"])]), config(rule()))
    assert any(row.duplicate_type == "SOURCE_REFERENCE_REUSED" for row in result.duplicate_findings)
    assert "source_reference_reused" in result.human_review_reasons


def test_conflicting_representations_of_same_line_id_are_not_grouped():
    result = run_py11(request([item("same", code="A"), item("same", code="B"), item("other")]), config(rule()))
    assert result.overall_status == AssessmentStatus.CONFLICT
    assert any(row.code == "duplicate_line_item_id" for row in result.conflict_findings)
    assert result.proposed_groups == []


def test_multiple_proposed_groups_and_incompatibility_are_traceable():
    criteria = [{"field": "service_code", "mode": "allowed_group",
                 "allowed_value_groups": [["A", "B"], ["C", "D"]]}]
    result = run_py11(request([item(x, code=code) for x, code in zip("abcd", "ABCD")]),
                      config(rule(criteria=criteria, min_count=2)))
    assert group_ids(result) == [{"a", "b"}, {"c", "d"}]
    assert result.proposed_groups[0].rule_reference.rule_version == "fixture-v1"
    assert all(group.grouping_rationale for group in result.proposed_groups)


def test_incompatible_singletons_below_minimum_remain_unassigned_with_explanation():
    result = run_py11(request([item("a", code="A"), item("b", code="B")]), config(rule(min_count=2)))
    assert result.overall_status == AssessmentStatus.FAIL
    assert len(result.unassigned_line_items) == 2
    assert all(row.explanation for row in result.unassigned_line_items)


def test_no_applicable_rule_returns_unknown_and_unassigned_items():
    result = run_py11(request([item("a")]))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert result.unassigned_line_items[0].reason_code == "no_applicable_approved_rule"


def test_rule_requires_human_review_even_when_groups_pass():
    result = run_py11(request([item("a"), item("b")]), config(rule(review=True)))
    assert result.overall_status == AssessmentStatus.NEEDS_REVIEW
    assert result.human_review_required is True


def test_deterministic_repeated_execution():
    payload, rules = request([item("b"), item("a")]), config(rule())
    first, second = run_py11(deepcopy(payload), deepcopy(rules)), run_py11(deepcopy(payload), deepcopy(rules))
    assert decision_fields(first) == decision_fields(second)


def test_invalid_input_returns_structured_safe_error():
    result = run_py11({"dispute_id": "", "line_items": [], "private": "secret"})
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert result.validation_errors
    assert "secret" not in str(result.model_dump())


def test_optional_py05_py07_py08_context_does_not_change_batch_compatibility():
    payload = request([item("a"), item("b")])
    baseline = run_py11(payload, config(rule()))
    payload.update({"py05_qpa_context": {"status": "fail"},
                    "py07_context": {"eligibility": "unknown"},
                    "py08_context": {"deadline": "overdue"}})
    with_context = run_py11(payload, config(rule()))
    assert decision_fields(baseline) == decision_fields(with_context)


def test_langgraph_workflow_returns_structured_batch_response():
    from backend.app.modules.payer_preidr.agents.py11_batching.graph import build_py11_graph

    result = build_py11_graph().invoke({"payload": request([item("a"), item("b")]), "config": config(rule())})
    assert result["response"]["overall_status"] == "PASS"
    assert result["response"]["proposed_groups"][0]["included_line_item_ids"] == ["a", "b"]


def test_production_registry_is_empty_and_not_seeded_with_test_rules():
    assert PRODUCTION_BATCHING_RULES == ()
    assert default_config().rules == []


def test_approved_production_rule_requires_governance_and_source_metadata():
    rule_data = rule(fixture_only=False, owner="business", approver="legal")
    rule_data.pop("source_pinpoint")
    with pytest.raises(ValidationError):
        BatchingRule.model_validate(rule_data)


def test_rule_applicability_conditions_and_date_window_are_not_inferred():
    config_rule = rule(applicability_date_basis="service_date", effective_from="2026-01-01",
                       effective_to="2026-12-31", applicability_conditions={"jurisdiction.state": "NY"})
    result = run_py11(request([item("a"), item("b")]), config(config_rule))
    assert result.overall_status == AssessmentStatus.UNKNOWN
    assert result.proposed_groups == []

    matching = run_py11(request([item("a"), item("b")], jurisdiction_context={"state": "NY"}),
                        config(config_rule))
    assert matching.proposed_groups
