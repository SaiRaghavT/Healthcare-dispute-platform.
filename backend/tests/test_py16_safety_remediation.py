"""Stage 2 adversarial readiness tests; synthetic policies, no external actions."""
from copy import deepcopy

import pytest

from test_py16_idr_readiness import base, config, passing_context, py05, py07, py08, py11, py13
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import Dimension, PY16Request


def context(**updates):
    return base(**passing_context(
        py15_negotiation_result=run_py15({"dispute_id": "D-16"}),
        evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "e1"}],
        **updates))


def dimension(result, name):
    return next(d for d in result.dimensions if d.dimension == name)


@pytest.mark.parametrize("omitted", [None, *list(Dimension)])
def test_empty_or_incomplete_policy_is_rejected(omitted):
    rule = {**config()["rules"][0], "required_dimensions": [] if omitted is None else
            [d.value for d in Dimension if d != omitted]}
    result = run_py16(context(), config(rules=[rule]))
    assert result.overall_status == "UNKNOWN"
    assert result.validation_errors


@pytest.mark.parametrize("field", ["required_dimensions", "critical_blocker_dimensions",
                                    "required_evidence_types", "required_approval_ids"])
def test_duplicate_policy_requirements_rejected(field):
    values = [d.value for d in Dimension] + ["qpa"] if field == "required_dimensions" else (
        ["qpa", "qpa"] if field == "critical_blocker_dimensions" else ["x", "x"])
    result = run_py16(context(), config(rules=[{**config()["rules"][0], field: values}]))
    assert result.validation_errors


def test_all_caller_applicability_exemptions_are_untrusted():
    result = run_py16(base(case_metadata={"dimension_applicability": {
        d.value: "NOT_APPLICABLE" for d in Dimension}}), config())
    assert result.overall_status == "UNKNOWN"
    assert all(d.status != "NOT_APPLICABLE" for d in result.dimensions)


def test_applicability_cannot_hide_failure_or_mandatory_approval():
    payload = context(py07_eligibility_result=py07("FAIL"), case_metadata={
        "dimension_applicability": {"eligibility": "NOT_APPLICABLE", "approval": "NOT_APPLICABLE"}})
    result = run_py16(payload, config(rules=[{**config()["rules"][0], "required_approval_ids": ["legal"]}]))
    assert dimension(result, "eligibility").status == "FAIL"
    assert any("legal" in a for a in result.pending_approvals)
    assert result.overall_status == "NOT_READY"


@pytest.mark.parametrize("updates,expected", [
    ({"potential_federal_idr_eligibility": False}, "CONFLICT"),
    ({"potential_federal_idr_eligibility": None}, "UNKNOWN"),
    ({"missing_information": ["jurisdiction"]}, "UNKNOWN"),
    ({"conflicting_information": ["pathway evidence"]}, "CONFLICT"),
    ({"findings": [{"code": "ineligible", "status": "FAIL", "explanation": "not eligible"}]}, "CONFLICT"),
    ({"findings": [{"code": "missing", "status": "UNKNOWN", "explanation": "missing"}]}, "UNKNOWN"),
    ({"review_reason_codes": ["review jurisdiction"]}, "REQUIRES_REVIEW"),
    ({"rule_evaluations": [{"rule_id": "r", "rule_version": "1", "source_reference": "fixture",
                            "status": "PASS", "explanation": "test", "human_review_required": True}]}, "REQUIRES_REVIEW"),
])
def test_eligibility_details_override_passing_summary(updates, expected):
    result = run_py16(context(py07_eligibility_result={**py07(), **updates}), config())
    assert dimension(result, "eligibility").status == expected
    assert next(s for s in result.upstream_agent_statuses if s.agent == "PY-07").status == "PASS"


@pytest.mark.parametrize("updates,expected", [
    ({"conflicting_events": ["open_negotiation_end_date"]}, "CONFLICT"),
    ({"missing_events": ["idr_initiation_date"]}, "UNKNOWN"),
    ({"invalid_events": ["open_negotiation_end_date"]}, "UNKNOWN"),
    ({"human_review_required": True}, "REQUIRES_REVIEW"),
    ({"review_reason_codes": ["unresolved"]}, "REQUIRES_REVIEW"),
    ({"calculated_due_date": "2026-01-01"}, "CONFLICT"),
    ({"days_overdue": 2}, "CONFLICT"),
    ({"days_remaining": -1}, "CONFLICT"),
])
def test_nested_deadline_details_override_summary(updates, expected):
    value = py08()
    value["deadline_results"][0]["human_review_required"] = False
    value["deadline_results"][0].update(updates)
    result = run_py16(context(py08_deadline_result=value), config())
    assert dimension(result, "deadline").status == expected


@pytest.mark.parametrize("field,expected", [("conflicting_event_information", "CONFLICT"),
                                           ("missing_event_information", "UNKNOWN"),
                                           ("invalid_event_information", "UNKNOWN")])
def test_deadline_top_level_event_details(field, expected):
    result = run_py16(context(py08_deadline_result={**py08(), field: ["open_negotiation_end_date"]}), config())
    assert dimension(result, "deadline").status == expected


@pytest.mark.parametrize("status,expected", [("UNKNOWN", "UNKNOWN"), ("CONFLICT", "CONFLICT"),
                                          ("NEEDS_REVIEW", "REQUIRES_REVIEW"), ("FAIL", "FAIL"),
                                          ("PASS", "REQUIRES_REVIEW")])
def test_unassigned_batch_members_never_disappear(status, expected):
    value = py11(unassigned_line_items=[{"line_item_id": "L1", "status": status,
                "reason_code": "unresolved", "explanation": "not in an approved group"}])
    result = run_py16(context(py11_batching_result=value), config())
    assert dimension(result, "batching").status == expected


@pytest.mark.parametrize("kind,expected", [("CONFIRMED", "CONFLICT"), ("CONFLICTING_REPRESENTATION", "CONFLICT"),
                                         ("POTENTIAL", "REQUIRES_REVIEW"), ("SOURCE_REFERENCE_REUSED", "REQUIRES_REVIEW")])
def test_batch_duplicate_findings_are_gated(kind, expected):
    value = py11(duplicate_findings=[{"duplicate_type": kind, "line_item_ids": ["L1"],
                "explanation": "duplicate membership", "human_review_required": True}])
    assert dimension(run_py16(context(py11_batching_result=value), config()), "batching").status == expected


@pytest.mark.parametrize("updates,expected", [
    ({"priority_status": "UNSUPPORTED_VERSION"}, "UNKNOWN"),
    ({"missing_information": ["upstream assessment"]}, "UNKNOWN"),
    ({"human_review_reasons": ["unresolved finding"]}, "REQUIRES_REVIEW"),
    ({"escalation_reasons": ["unresolved escalation"]}, "REQUIRES_REVIEW"),
])
def test_triage_fails_closed(updates, expected):
    result = run_py16(context(py13_triage_result={**py13(), **updates}), config())
    assert dimension(result, "triage").status == expected


@pytest.mark.parametrize("field,dim", [("py07_eligibility_result", "eligibility"),
    ("py08_deadline_result", "deadline"), ("py11_batching_result", "batching"),
    ("py12_financial_result", "financial"), ("py13_triage_result", "triage"),
    ("py15_negotiation_result", "negotiation")])
def test_upstream_validation_errors_override_summary_and_retain_identity(field, dim):
    payload = context()
    raw = payload[field]
    raw = raw.model_dump(mode="python") if hasattr(raw, "model_dump") else deepcopy(raw)
    raw["validation_errors"] = ["upstream_unavailable"]
    payload[field] = raw
    result = run_py16(payload, config())
    assert dimension(result, dim).status == "UNKNOWN"
    status = next(s for s in result.upstream_agent_statuses if s.assessment_id == str(raw["assessment_id"]))
    assert status.present
    assert any("upstream_unavailable" in m for m in result.missing_requirements)


@pytest.mark.parametrize("approval", [
    {"status": "APPROVED", "approved_by": "caller", "approved_at": "2099-01-01T00:00:00Z"},
    {"status": "PENDING", "approved_by": "caller", "approved_at": "2026-01-01T00:00:00Z"},
    {"status": "REJECTED", "approved_by": "caller", "approved_at": "2026-01-01T00:00:00Z"},
])
def test_invalid_approval_lifecycle_is_rejected(approval):
    result = run_py16(context(approvals=[{"approval_id": "legal", "description": "approval", **approval}]), config())
    assert result.overall_status == "UNKNOWN"
    assert result.validation_errors


def test_duplicate_approval_ids_are_rejected():
    approval = {"approval_id": "legal", "description": "approval", "status": "PENDING"}
    result = run_py16(context(approvals=[approval, approval]), config())
    assert result.validation_errors


def test_caller_approval_is_not_authoritative():
    result = run_py16(context(approvals=[{"approval_id": "legal", "description": "approval",
        "status": "APPROVED", "approved_by": "caller", "approved_at": "2026-01-01T00:00:00Z"}]), config())
    assert dimension(result, "approval").status == "REQUIRES_REVIEW"
    assert any("not verified" in reason.lower() for reason in result.human_review_requirements)


def test_negotiation_explicitly_reports_missing_completion_contract():
    result = run_py16(context(), config())
    assert dimension(result, "negotiation").status in {"UNKNOWN", "REQUIRES_REVIEW"}
    assert any("negotiation_completion" in m for m in result.missing_requirements)
    assert result.audit_inputs["upstream_results"]["PY-15"]["approval_status"] == "NOT_APPROVED"
    assert not result.is_submission_authorization


def test_mutated_typed_request_is_revalidated():
    payload = PY16Request.model_validate(context())
    payload.approvals = [{"approval_id": "legal", "description": "future", "status": "APPROVED",
                          "approved_by": "caller", "approved_at": "2099-01-01T00:00:00Z"}]
    result = run_py16(payload, config())
    assert result.validation_errors


@pytest.mark.parametrize("finding,expected", [("fail", "FAIL"), ("unknown", "UNKNOWN"), ("conflict", "CONFLICT")])
def test_qpa_nested_findings_cannot_be_hidden(finding, expected):
    raw = {**py05(), "findings": [{"code": "nested", "status": finding, "message": "unresolved"}]}
    assert dimension(run_py16(context(py05_qpa_result=raw), config()), "qpa").status == expected


def test_orchestrator_keeps_response_contract_and_upstream_identity():
    from test_payer_preidr_orchestrator import request
    from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator
    result = run_payer_orchestrator(request())
    assert result.py16_result.dispute_id == result.dispute_id
    assert result.py16_result.correlation_id == result.correlation_id
    statuses = {s.agent: s for s in result.py16_result.upstream_agent_statuses}
    assert statuses["PY-15"].assessment_id == str(result.py15_result.assessment_id)
    assert result.human_review_required and not result.is_submission_authorization


def batch_group(identifier="G1", members=None, **updates):
    result = dict(group_id=identifier, included_line_item_ids=members or ["L1"],
        rule_reference=dict(rule_id="fixture", rule_version="1", source_reference="test-fixture"),
        grouping_rationale="synthetic", human_review_required=False,
        line_count_validation=dict(actual_count=len(members or ["L1"]), minimum_count=1,
                                   maximum_count=10, status="PASS", explanation="synthetic"))
    result.update(updates)
    return result


@pytest.mark.parametrize("groups,unassigned", [
    ([batch_group("G1"), batch_group("G2")], []),
    ([batch_group(members=["L1", "L1"])], []),
    ([batch_group()], [{"line_item_id": "L1", "status": "PASS", "reason_code": "unassigned", "explanation": "test"}]),
    ([batch_group("G1", ["L1"]), batch_group("G1", ["L2"])], []),
])
def test_conflicting_batch_membership(groups, unassigned):
    value = py11(proposed_groups=groups, unassigned_line_items=unassigned)
    assert dimension(run_py16(context(py11_batching_result=value), config()), "batching").status == "CONFLICT"


@pytest.mark.parametrize("detail,status", [("UNKNOWN", "UNKNOWN"), ("FAIL", "FAIL"),
                                          ("CONFLICT", "CONFLICT"), ("NEEDS_REVIEW", "REQUIRES_REVIEW")])
def test_nested_batch_compatibility(detail, status):
    group = batch_group(compatibility_results=[dict(field="provider_id", status=detail, explanation="test")])
    result = run_py16(context(py11_batching_result=py11(proposed_groups=[group])), config())
    assert not result.validation_errors
    assert dimension(result, "batching").status == status


def test_deadline_without_due_date_remains_unknown():
    value = py08()
    value["deadline_results"][0].pop("calculated_due_date")
    assert dimension(run_py16(context(py08_deadline_result=value), config()), "deadline").status == "UNKNOWN"


@pytest.mark.parametrize("statuses,critical,policy,expected", [
    (["FAIL", "CONFLICT", "UNKNOWN", "REQUIRES_REVIEW"], {"qpa"}, True, "BLOCKED"),
    (["CONFLICT", "FAIL", "UNKNOWN", "REQUIRES_REVIEW"], set(), True, "CONFLICT"),
    (["FAIL", "UNKNOWN", "REQUIRES_REVIEW"], set(), True, "NOT_READY"),
    (["UNKNOWN", "REQUIRES_REVIEW"], set(), True, "UNKNOWN"),
    (["REQUIRES_REVIEW", "PASS"], set(), True, "READY_FOR_HUMAN_REVIEW"),
    (["PASS", "PASS"], set(), True, "READY_FOR_NEXT_STAGE"),
    (["PASS"], set(), False, "UNKNOWN"),
    (["NOT_APPLICABLE"], set(), True, "UNKNOWN"),
    ([], set(), True, "UNKNOWN"),
])
def test_full_aggregation_precedence(statuses, critical, policy, expected):
    # Pure aggregation fixtures do not assert that a real PY-15 completion exists.
    from app.modules.payer_preidr.agents.py16_idr_readiness.service import aggregate_status
    from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import DimensionAssessment
    dims = [DimensionAssessment(dimension=dim, status=status, source_agent="fixture",
             source_status=status, explanation="synthetic") for dim, status in zip(Dimension, statuses)]
    assert aggregate_status(dims, {d.dimension for d in dims}, critical, policy) == expected


def test_missing_dimension_and_review_flag_cannot_be_passed_by_aggregation():
    from app.modules.payer_preidr.agents.py16_idr_readiness.service import aggregate_status
    from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import DimensionAssessment
    dim = DimensionAssessment(dimension="qpa", status="PASS", source_agent="fixture",
                              source_status="pass", explanation="synthetic", human_review_required=True)
    assert aggregate_status([dim], {"qpa"}, set(), True) == "READY_FOR_HUMAN_REVIEW"
    assert aggregate_status([dim], {"qpa", "eligibility"}, set(), True) == "UNKNOWN"


def test_missing_approval_cannot_be_disabled_by_required_false():
    value = context(approvals=[dict(approval_id="legal", description="review", required=False, status="PENDING")])
    result = run_py16(value, config(rules=[{**config()["rules"][0], "required_approval_ids": ["legal"]}]))
    assert dimension(result, "approval").status == "REQUIRES_REVIEW"
    assert result.pending_approvals


def test_future_policy_approval_does_not_activate_rule():
    rule = {**config()["rules"][0], "approved_at": "2099-01-01T00:00:00Z"}
    result = run_py16(context(), config(rules=[rule]))
    assert result.rule_id is None and result.overall_status == "UNKNOWN"


def test_mutated_policy_cannot_remove_mandatory_dimensions():
    from app.modules.payer_preidr.agents.py16_idr_readiness.schemas import PY16Config
    policy = PY16Config.model_validate(config())
    policy.rules[0].required_dimensions.clear()
    assert run_py16(context(), policy).validation_errors


@pytest.mark.parametrize("status,missing,expected", [
    ("CONFLICT", [], "CONFLICT"), ("FAIL", [], "FAIL"), ("UNKNOWN", [], "UNKNOWN"),
    ("NEEDS_REVIEW", [], "REQUIRES_REVIEW"), ("PASS", ["payment proof"], "UNKNOWN"),
])
def test_nested_financial_scenario_cannot_hide_unresolved_findings(status, missing, expected):
    from test_py16_idr_readiness import py12
    scenario = dict(scenario_id="s1", scenario_type="settlement", status=status,
        gross_payment=None, costs=None, total_exposure=None, delta_vs_baseline=None,
        currency="USD", missing_information=missing)
    raw = py12(scenarios=[scenario])
    result = run_py16(context(py12_financial_result=raw), config())
    assert not result.validation_errors
    assert dimension(result, "financial").status == expected


@pytest.mark.parametrize("status,due", [("OVERDUE", "2026-12-01"), ("APPROACHING", "2026-01-01"),
                                       ("DUE", "2026-01-01")])
def test_contradictory_deadline_status_and_date(status, due):
    value = py08(status)
    value["deadline_results"][0]["calculated_due_date"] = due
    result = run_py16(context(py08_deadline_result=value), config())
    assert dimension(result, "deadline").status == "CONFLICT"
