"""Synthetic Stage 2 regressions; fixtures do not encode eligibility law."""
from copy import deepcopy
from decimal import Decimal

import pytest

from app.modules.payer_preidr.agents.py07_eligibility_pathway import agent, graph
from app.modules.payer_preidr.agents.py07_eligibility_pathway.agent import run_py07
from app.modules.payer_preidr.agents.py07_eligibility_pathway.schemas import (
    EligibilityAssessmentRequest, PY07Config, RuleCondition,
)
from app.modules.payer_preidr.agents.py07_eligibility_pathway.service import assess_eligibility
from app.modules.payer_preidr.agents.py07_eligibility_pathway.rules import evaluate_condition
from app.modules.payer_preidr.graph import orchestrator
from app.modules.payer_preidr.graph.orchestrator_schemas import AgentName, AgentRunStatus


def payload(value="abc", **updates):
    return {
        "dispute_id": "SYNTH-PY07-2",
        "assessment_id": "00000000-0000-0000-0000-000000000007",
        "correlation_id": "stage2-synthetic",
        "context": {"service": {"x": {
            "value": value, "availability": "available", "source": "synthetic",
            "evidence_refs": ["fact-evidence"],
        }}},
        **updates,
    }


def config(operator="eq", expected="abc"):
    return {
        "ruleset_version": "synthetic-stage2-v1", "allow_test_fixtures": True,
        "rules": [{
            "rule_id": "SYNTH-ONLY", "name": "Synthetic condition",
            "enabled": True, "approval_status": "approved", "fixture_only": True,
            "rule_version": "fixture-v1", "source_reference": "test-fixture://stage2",
            "evaluation": {"conditions": [{
                "fact_path": "service.x", "operator": operator, "expected_value": expected,
            }], "human_review_required": False},
        }],
    }


def execute(mode, request, cfg):
    if mode == "graph":
        return run_py07(request, cfg)
    return assess_eligibility(
        EligibilityAssessmentRequest.model_validate(request), PY07Config.model_validate(cfg),
    )


def assert_unknown(result):
    assert result.assessment_status == "UNKNOWN"
    assert result.potential_federal_idr_eligibility is None
    assert result.human_review_required


@pytest.mark.parametrize("mode", ["service", "graph"])
def test_regression_incomparable_condition_cannot_pass(mode):
    result = execute(mode, payload(), config("gt", 5))
    assert_unknown(result)
    assert "Incomparable" in result.rule_evaluations[0].explanation
    assert result.rule_evaluations[0].evidence_references == ["fact-evidence"]


def test_regression_node_failure_cannot_be_overwritten(monkeypatch):
    def fail(_state):
        raise RuntimeError("sensitive-exception-detail")
    monkeypatch.setattr(graph, "_detect_conflicts", fail)
    result = run_py07(payload(), config())
    assert_unknown(result)
    assert result.validation_errors
    assert "sensitive-exception-detail" not in result.model_dump_json()


@pytest.mark.parametrize("mode", ["service", "graph"])
def test_regression_nonempty_envelope_evidence(mode):
    result = execute(mode, payload(evidence_references=["envelope-evidence"]), config())
    assert result.assessment_status == "PASS"
    assert not result.validation_errors
    assert result.evidence_references == ["envelope-evidence", "fact-evidence"]


@pytest.mark.parametrize("function", ["select_rules", "_evaluate_rule"])
def test_regression_selection_and_evaluation_failures_are_visible(function, monkeypatch):
    def fail(*args):
        raise RuntimeError("sensitive-exception-detail")
    monkeypatch.setattr(graph, function, fail)
    result = run_py07(payload(), config())
    assert_unknown(result)
    assert result.validation_errors
    assert "sensitive-exception-detail" not in result.model_dump_json()


def test_regression_invalid_configuration_preserves_typed_identifiers():
    request = EligibilityAssessmentRequest.model_validate(payload())
    result = run_py07(request, {"invalid": True})
    assert_unknown(result)
    assert result.dispute_id == request.dispute_id
    assert result.assessment_id == request.assessment_id
    assert result.correlation_id == request.correlation_id
    assert result.validation_errors


@pytest.mark.parametrize("mode", ["service", "graph"])
@pytest.mark.parametrize("active_rule", [False, True])
def test_regression_unreferenced_conflicting_fact_is_reported(mode, active_rule):
    request = payload()
    request["context"]["plan"] = {"funding": {
        "availability": "conflict", "reason": "Synthetic sources disagree",
        "source": "synthetic-plan", "evidence_refs": ["plan-a", "plan-b"],
    }}
    original = deepcopy(request)
    result = execute(mode, request, config() if active_rule else {})
    assert result.assessment_status == "CONFLICT"
    assert result.human_review_required
    assert result.potential_federal_idr_eligibility is None
    assert "plan.funding" in result.conflicting_information
    finding = next(f for f in result.findings if f.code == "material_fact_conflict")
    assert "plan.funding" in finding.explanation
    assert "Synthetic sources disagree" in finding.explanation
    assert finding.evidence_references == ["plan-a", "plan-b"]
    assert request == original


@pytest.mark.parametrize("mode", ["service", "graph"])
@pytest.mark.parametrize("operator,actual,expected,status", [
    ("eq", "abc", "abc", "PASS"), ("eq", "abc", "xyz", "FAIL"),
    ("ne", "abc", "xyz", "PASS"), ("ne", "abc", "abc", "FAIL"),
    ("in", "abc", ["abc", "xyz"], "PASS"), ("in", "abc", ["xyz"], "FAIL"),
    ("not_in", "abc", ["xyz"], "PASS"), ("not_in", "abc", ["abc"], "FAIL"),
    ("exists", False, None, "PASS"), ("exists", 0, None, "PASS"),
    ("gt", 6, 5, "PASS"), ("gt", 5, 5, "FAIL"),
    ("gte", 5, 5, "PASS"), ("gte", 4, 5, "FAIL"),
    ("lt", 4, 5, "PASS"), ("lt", 5, 5, "FAIL"),
    ("lte", 5, 5, "PASS"), ("lte", 6, 5, "FAIL"),
    ("gt", "b", "a", "PASS"), ("in", "a", {"a": True}, "PASS"),
    ("in", "a", "abc", "PASS"),
])
def test_supported_comparisons(mode, operator, actual, expected, status):
    result = execute(mode, payload(actual), config(operator, expected))
    assert result.assessment_status == status
    assert result.rule_evaluations[0].status == status
    assert result.human_review_required == (status != "PASS")
    assert not result.validation_errors


@pytest.mark.parametrize("mode", ["service", "graph"])
@pytest.mark.parametrize("operator,actual,expected", [
    ("gt", "abc", 5), ("gte", {}, 5), ("lt", [], 5), ("lte", 5, None),
    ("in", "a", 1), ("not_in", "a", None), ("in", [], {"a": True}),
    ("gt", True, 0), ("lt", 0, False),
    ("ne", Decimal("NaN"), 1), ("gt", Decimal("sNaN"), 1),
    ("lte", float("inf"), 1), ("eq", float("nan"), 1),
])
def test_invalid_operands_are_explicit_unknowns(mode, operator, actual, expected):
    result = execute(mode, payload(actual), config(operator, expected))
    assert_unknown(result)
    assert result.rule_evaluations[0].status == "UNKNOWN"
    assert any(word in result.rule_evaluations[0].explanation
               for word in ("Incomparable", "Invalid"))
    assert result.findings[0].code == "rule_unknown"


def test_unknown_operator_is_rejected_publicly_and_defensively():
    result = run_py07(payload(), config("unsupported", 1))
    assert_unknown(result)
    assert result.validation_errors
    assert "operator" in result.validation_errors[0]
    # Even an internal caller bypassing Pydantic must not receive PASS.
    condition = RuleCondition.model_construct(
        fact_path="service.x", operator="unsupported", expected_value=1,
    )
    status, explanation, refs = evaluate_condition(
        EligibilityAssessmentRequest.model_validate(payload()), condition,
    )
    assert status == "UNKNOWN"
    assert "Unsupported operator" in explanation
    assert refs == ["fact-evidence"]


@pytest.mark.parametrize("mode", ["service", "graph"])
@pytest.mark.parametrize("operator", ["exists", "eq", "not_in"])
def test_missing_facts_never_pass_even_exists_or_negative_comparisons(mode, operator):
    result = execute(mode, payload(context={}), config(operator, []))
    assert_unknown(result)
    assert result.missing_information == ["service.x"]
    assert not result.conflicting_information


@pytest.mark.parametrize("mode", ["service", "graph"])
@pytest.mark.parametrize("refs", [[], ["envelope-a", "envelope-a", "envelope-b"]])
def test_evidence_references_are_opaque_deduplicated_and_not_verified(mode, refs):
    result = execute(mode, payload(evidence_references=refs), config())
    assert result.evidence_references == list(dict.fromkeys(refs + ["fact-evidence"]))
    assert result.assessment_status == "PASS"
    assert "verification_status" not in result.model_dump()
    assert "page_number" not in result.model_dump_json()


@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("stage", [
    "_validate_request", "_normalize_facts", "_select_approved_rules", "_evaluate_rules",
    "_detect_conflicts", "_aggregate_results", "_determine_human_review",
])
def test_every_graph_stage_failure_is_terminal_with_identifiers(stage, typed, monkeypatch):
    def fail(_state):
        raise RuntimeError("never expose this synthetic exception")
    monkeypatch.setattr(graph, stage, fail)
    request = EligibilityAssessmentRequest.model_validate(payload()) if typed else payload()
    result = run_py07(request, config())
    assert_unknown(result)
    assert result.dispute_id == payload()["dispute_id"]
    assert str(result.assessment_id) == payload()["assessment_id"]
    assert result.correlation_id == payload()["correlation_id"]
    assert result.validation_errors
    assert stage.lstrip("_") in result.validation_errors[0]
    assert "processing failed" in result.validation_errors[0]
    assert "never expose" not in result.model_dump_json()
    assert "system_error" in result.review_reason_codes


@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("failure", ["exception", "invalid_response"])
def test_public_boundary_fallbacks_preserve_identifiers(typed, failure, monkeypatch):
    class BrokenGraph:
        def invoke(self, state):
            if failure == "exception":
                raise RuntimeError("private exception")
            return {"response": {"malformed": "private value"}}
    monkeypatch.setattr(agent, "build_py07_graph", BrokenGraph)
    request = EligibilityAssessmentRequest.model_validate(payload()) if typed else payload()
    result = run_py07(request, config())
    assert_unknown(result)
    assert result.dispute_id == payload()["dispute_id"]
    assert str(result.assessment_id) == payload()["assessment_id"]
    assert result.correlation_id == payload()["correlation_id"]
    assert result.validation_errors
    assert "private" not in result.model_dump_json()


@pytest.mark.parametrize("typed", [False, True])
def test_invalid_configuration_preserves_all_identifiers_and_reports_safe_error(typed):
    request = EligibilityAssessmentRequest.model_validate(payload()) if typed else payload()
    result = run_py07(request, {"rules": "sensitive-invalid-value"})
    assert_unknown(result)
    assert result.dispute_id == payload()["dispute_id"]
    assert str(result.assessment_id) == payload()["assessment_id"]
    assert result.correlation_id == payload()["correlation_id"]
    assert "schema validation failed" in result.validation_errors[0]
    assert "sensitive-invalid-value" not in result.model_dump_json()


@pytest.mark.parametrize("mode", ["service", "graph"])
def test_explicit_conflict_records_and_fact_provenance_remain_unchanged(mode):
    request = payload()
    request["context"]["conflicts"] = [{
        "fact_path": "plan.funding", "values": ["synthetic-a", "synthetic-b"],
        "explanation": "Both synthetic records retained", "evidence_refs": ["a", "b"],
    }]
    original = deepcopy(request)
    typed = EligibilityAssessmentRequest.model_validate(request)
    snapshot = typed.model_dump(mode="python")
    result = execute(mode, typed, config())
    assert result.assessment_status == "CONFLICT"
    assert result.human_review_required
    assert result.conflicting_information == ["plan.funding"]
    finding = next(f for f in result.findings if f.code == "material_fact_conflict")
    assert "Both synthetic records retained" in finding.explanation
    assert finding.evidence_references == ["a", "b"]
    assert typed.model_dump(mode="python") == snapshot
    assert request == original


def test_failure_preserves_completed_findings_and_evidence(monkeypatch):
    def fail(_state):
        raise RuntimeError("private")
    monkeypatch.setattr(graph, "_aggregate_results", fail)
    result = run_py07(payload(evidence_references=["envelope"]), config())
    assert_unknown(result)
    assert result.rule_evaluations[0].status == "PASS"
    assert result.rule_evaluations[0].source_reference == "test-fixture://stage2"
    assert any(f.code == "rule_pass" for f in result.findings)
    assert any(f.code == "system_error" for f in result.findings)
    assert result.evidence_references == ["envelope", "fact-evidence"]
    assert result.ruleset_version == "synthetic-stage2-v1"


@pytest.mark.parametrize("mode", ["service", "graph"])
def test_conflict_unknown_fail_pass_precedence(mode):
    cfg = config()
    failed = deepcopy(cfg["rules"][0])
    failed["rule_id"] = "FAIL"
    failed["evaluation"]["conditions"][0]["expected_value"] = "xyz"
    cfg["rules"].append(failed)
    assert execute(mode, payload(), cfg).assessment_status == "FAIL"
    unknown = deepcopy(failed)
    unknown["rule_id"] = "UNKNOWN"
    unknown["evaluation"]["conditions"][0]["fact_path"] = "plan.absent"
    cfg["rules"].append(unknown)
    assert_unknown(execute(mode, payload(), cfg))
    request = payload()
    request["context"]["plan"] = {"funding": {"availability": "conflict"}}
    result = execute(mode, request, cfg)
    assert result.assessment_status == "CONFLICT"
    assert result.human_review_required
    assert len(result.rule_evaluations) == 3


@pytest.mark.parametrize("mode", ["service", "graph"])
@pytest.mark.parametrize("qpa_status", [None, "pass", "fail", "unknown", "conflict"])
def test_optional_qpa_context_never_changes_screening(mode, qpa_status):
    request = payload()
    if qpa_status is not None:
        request["qpa_validation_context"] = {"status": qpa_status, "validation_scope": "data_quality_only"}
    assert execute(mode, request, config()).assessment_status == "PASS"
    assert_unknown(execute(mode, request, {}))


@pytest.mark.parametrize("mode", ["service", "graph"])
def test_decimal_comparisons_do_not_round(mode):
    value = Decimal("100.000000000000000000000000000001")
    result = execute(mode, payload(value), config("gt", Decimal("100")))
    assert result.assessment_status == "PASS"


def orchestration_payload(py07_payload):
    dispute, correlation = py07_payload["dispute_id"], py07_payload["correlation_id"]
    identity = {"dispute_id": dispute, "correlation_id": correlation}
    return {
        **identity,
        "py05_input": {"claim": {"claim_number": "SYNTH-CLAIM"}, "observations": []},
        "py07_input": py07_payload, "py07_config": config(),
        "py08_input": {**identity, "events": []},
        "py11_input": {**identity, "line_items": [{"line_item_id": "synthetic-line"}]},
        "py12_input": {**identity, "financials": {"currency": "USD"}, "scenarios": []},
        "py13_context": {**identity, "claim_number": "SYNTH-CLAIM"},
        "py15_context": {**identity, "claim_number": "SYNTH-CLAIM"},
        "py16_context": identity,
    }


def test_orchestrator_keeps_independent_results_and_skips_dependents_on_py07_failure(monkeypatch):
    def fail(_state):
        raise RuntimeError("private")
    monkeypatch.setattr(graph, "_detect_conflicts", fail)
    result = orchestrator.run_payer_orchestrator(orchestration_payload(payload()))
    assert_unknown(result.py07_result)
    metadata = {m.agent: m for m in result.agent_execution}
    assert metadata[AgentName.PY07].status == AgentRunStatus.VALIDATION_FAILURE
    assert result.py05_result is not None
    assert result.py08_result is not None
    assert result.py11_result is not None
    assert result.py12_result is not None
    assert result.py13_result is result.py15_result is result.py16_result is None
    assert result.human_review_required


def test_unreferenced_conflicts_and_evidence_reach_existing_downstream_contracts(monkeypatch):
    request = payload(evidence_references=["envelope-evidence"])
    request["context"]["plan"] = {"funding": {
        "availability": "conflict", "evidence_refs": ["plan-a", "plan-b"],
    }}
    received = {}
    for name, field in (("py13", "py07_eligibility_context"),
                        ("py15", "py07_eligibility_context"), ("py16", "py07_eligibility_result")):
        original = getattr(orchestrator, f"run_{name}")
        def spy(value, cfg=None, *, name=name, field=field, original=original):
            received[name] = getattr(value, field)
            return original(value, cfg)
        monkeypatch.setattr(orchestrator, f"run_{name}", spy)
    result = orchestrator.run_payer_orchestrator(orchestration_payload(request))
    assert result.py07_result.assessment_status == "CONFLICT"
    assert not result.agent_errors
    for name in ("py13", "py15", "py16"):
        assert received[name] == result.py07_result
        assert getattr(result, f"{name}_result") is not None
    assert "envelope-evidence" in result.py07_result.evidence_references
    assert "plan.funding" in result.py07_result.conflicting_information
    assert result.human_review_required
