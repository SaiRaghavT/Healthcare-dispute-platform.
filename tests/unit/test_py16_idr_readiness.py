from datetime import datetime, timezone
from uuid import uuid4

import pytest

from backend.app.modules.payer_preidr.agents.py16_idr_readiness import run_py16
from backend.app.modules.payer_preidr.agents.py16_idr_readiness.schemas import Dimension, ReadinessStatus
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from backend.app.modules.payer_preidr.agents.py15_negotiation_strategy.schemas import StrategyClass


def base(**updates):
    result = {"dispute_id": "D-16", "assessment_timestamp": "2026-11-11T12:00:00+00:00"}
    result.update(updates)
    return result


def config(**changes):
    result = {"ruleset_version": "test-set-v1", "allow_test_fixtures": True,
              "rules": [{"rule_id": "readiness-test", "rule_version": "1", "source_reference": "test-fixture://readiness",
                         "enabled": True, "approval_status": "approved", "fixture_only": True,
                         "required_dimensions": [d.value for d in Dimension]}]}
    result.update(changes)
    return result


def py05(status="pass"):
    return {"status": status, "claim_number": "CL-16", "validated_qpa": "50" if status == "pass" else None,
            "human_review_required": status != "pass", "rule_version": "qpa-v1"}


def py07(status="PASS", review=False):
    return {"dispute_id": "D-16", "assessment_id": str(uuid4()), "correlation_id": "c7",
            "assessment_status": status,
            "potential_federal_idr_eligibility": True if status == "PASS" else False if status == "FAIL" else None,
            "human_review_required": review, "ruleset_version": "elig-v1",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00"}


def py08(status="ON_TRACK", review=False):
    overall = "ON_TRACK" if status in {"ON_TRACK", "NOT_APPLICABLE"} else "UNKNOWN" if status == "UNKNOWN" else "CONFLICT" if status == "CONFLICT" else "RISK"
    due_date = {
        "ON_TRACK": "2026-11-25",
        "APPROACHING": "2026-11-12",
        "DUE": "2026-11-11",
        "OVERDUE": "2026-11-10",
    }.get(status)
    return {"dispute_id": "D-16", "assessment_id": str(uuid4()), "correlation_id": "c8",
            "overall_assessment_status": overall,
            "deadline_results": [{"status": status, "calculation_explanation": "Supplied test result.",
                                  "calculated_due_date": due_date,
                                  "days_remaining": 14 if status == "ON_TRACK" else None,
                                  "days_overdue": 1 if status == "OVERDUE" else None,
                                  "human_review_required": review or status not in {"ON_TRACK", "NOT_APPLICABLE"}}],
            "human_review_required": review, "assessment_timestamp": "2026-11-11T12:00:00+00:00",
            "ruleset_version": "deadline-v1", "software_version": "test"}


def py11(status="PASS", review=False, **extra):
    result = {"dispute_id": "D-16", "assessment_id": str(uuid4()), "correlation_id": "c11",
              "overall_status": status, "human_review_required": review,
              "ruleset_version": "batch-v1", "software_version": "test",
              "assessment_timestamp": "2026-11-11T12:00:00+00:00"}
    result.update(extra)
    return result


def py12(status="PASS", **extra):
    result = {"dispute_id": "D-16", "assessment_id": str(uuid4()), "correlation_id": "c12",
              "assessment_timestamp": "2026-11-11T12:00:00+00:00", "status": status, "currency": "USD",
              "current_payment_total": "10", "baseline_exposure": "25", "remaining_disputed_amount": "15",
              "scenarios": [], "calculations": [], "missing_information": [], "warnings": [],
              "human_review_required": status != "PASS", "human_review_reasons": [],
              "prediction_status": "UNAVAILABLE", "limitations": []}
    result.update(extra)
    return result


def py13(review=False, escalation=False):
    return {"dispute_id": "D-16", "assessment_id": str(uuid4()), "correlation_id": "c13",
            "assessment_timestamp": "2026-11-11T12:00:00+00:00", "priority": "LOW", "priority_status": "CONFIGURED",
            "overall_score": "1", "dimensions": [], "escalation_required": escalation,
            "escalation_reasons": ["review escalation"] if escalation else [], "human_review_required": review,
            "human_review_reasons": [], "recommended_actions": [], "selected_rule_id": "triage-test",
            "selected_rule_version": "1", "ruleset_version": "triage-v1", "software_version": "test",
            "missing_information": [], "warnings": []}


def passing_context(**changes):
    value = {"py05_qpa_result": py05(), "py07_eligibility_result": py07(),
             "py08_deadline_result": py08(), "py11_batching_result": py11(),
             "py12_financial_result": py12(), "py13_triage_result": py13(),
             "py15_negotiation_result": run_py15({
                 "dispute_id": "D-16",
                 "claim_id": "CL-16",
                 "claim_number": "CL-16",
                 "assessment_timestamp": "2026-11-11T12:00:00+00:00",
             })}
    value.update(changes)
    return value


def test_all_configured_dimensions_pass_and_graph_public_entry_point():
    # Every readiness dimension remains mandatory, including PY-15.
    py15_result = run_py15({"dispute_id": "D-16", "claim_id": "CL-16", "claim_number": "CL-16"}).model_copy(
        update={"recommendation_status": "RECOMMENDED", "strategy": StrategyClass.NEGOTIATE,
                "should_consider_negotiating": True, "human_review_required": False, "human_review_reasons": []})
    policy = config(rules=[{**config()["rules"][0], "required_dimensions": [
        "qpa", "eligibility", "deadline", "batching", "financial", "triage", "negotiation", "evidence", "approval"]}])
    result = run_py16(base(**passing_context(py15_negotiation_result=py15_result,
        evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "e-1"}])), policy)
    assert result.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
    assert result.is_submission_authorization is False
    assert result.rule_id == "readiness-test"
    assert result.audit_inputs["upstream_statuses"]["PY-05"] == "pass"
    assert result.audit_inputs["upstream_statuses"]["PY-15"] == "RECOMMENDED"
    assert next(d for d in result.dimensions if d.dimension == Dimension.NEGOTIATION).status.value == "REQUIRES_REVIEW"


@pytest.mark.parametrize("fields", [
    {"py05_qpa_result": None}, {"py07_eligibility_result": None}, {"py08_deadline_result": None},
    {"py11_batching_result": None}, {"py12_financial_result": None}, {"py13_triage_result": None},
])
def test_missing_individual_upstream_is_unknown(fields):
    payload = passing_context(**fields)
    payload.pop(next(iter(fields)))
    result = run_py16(base(**payload), config())
    assert result.overall_status == ReadinessStatus.UNKNOWN
    assert any(x.status.value == "UNKNOWN" for x in result.dimensions)


def test_multiple_missing_upstream_results_are_not_pass():
    result = run_py16(base(py05_qpa_result=None), config())
    assert result.overall_status == ReadinessStatus.UNKNOWN
    assert len([x for x in result.upstream_agent_statuses if not x.present]) == 7


@pytest.mark.parametrize("status,expected", [("fail", "FAIL"), ("conflict", "CONFLICT"), ("unknown", "UNKNOWN")])
def test_qpa_status_preserved(status, expected):
    result = run_py16(base(**passing_context(py05_qpa_result=py05(status))), config())
    assert next(d for d in result.dimensions if d.dimension == Dimension.QPA).status.value == expected


@pytest.mark.parametrize("status", ["FAIL", "UNKNOWN", "CONFLICT"])
def test_eligibility_status_preserved_without_legal_reassessment(status):
    result = run_py16(base(**passing_context(py07_eligibility_result=py07(status))), config())
    assert next(d for d in result.dimensions if d.dimension == Dimension.ELIGIBILITY).status.value == status


@pytest.mark.parametrize("deadline,overall", [("OVERDUE", "FAIL"), ("UNKNOWN", "UNKNOWN"), ("CONFLICT", "CONFLICT")])
def test_deadline_status_is_mapped_without_recalculation(deadline, overall):
    result = run_py16(base(**passing_context(py08_deadline_result=py08(deadline))), config())
    assert next(d for d in result.dimensions if d.dimension == Dimension.DEADLINE).status.value == overall


def test_batch_conflict_financial_incomplete_triage_escalation_and_negotiation_pending():
    result = run_py16(base(**passing_context(py11_batching_result=py11("CONFLICT"),
        py12_financial_result=py12("UNKNOWN", missing_information=["payment reconciliation"]),
        py13_triage_result=py13(review=True, escalation=True),
        py15_negotiation_result=run_py15({"dispute_id": "D-16", "claim_id": "CL-16", "claim_number": "CL-16"}))), config())
    assert result.overall_status == ReadinessStatus.CONFLICT
    assert next(d for d in result.dimensions if d.dimension == Dimension.BATCHING).status.value == "CONFLICT"
    assert next(d for d in result.dimensions if d.dimension == Dimension.FINANCIAL).status.value == "UNKNOWN"
    assert any("PY-13" in reason for reason in result.human_review_requirements)
    assert next(d for d in result.dimensions if d.dimension == Dimension.NEGOTIATION).status.value == "REQUIRES_REVIEW"


def test_evidence_missing_conflicting_and_references_are_not_verification():
    missing = run_py16(base(**passing_context(evidence=[])), config())
    assert next(d for d in missing.dimensions if d.dimension == Dimension.EVIDENCE).status.value == "UNKNOWN"
    conflict = run_py16(base(**passing_context(evidence=[{"evidence_type": "remittance", "status": "CONFLICT", "reference": "e-1"}])), config())
    assert conflict.overall_status == ReadinessStatus.CONFLICT
    assert "not verified" in conflict.evidence_completeness_summary


def test_pending_mandatory_approval_and_review_status():
    result = run_py16(base(**passing_context(evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "e1"}],
        approvals=[{"approval_id": "legal", "description": "review pathway", "required": True, "status": "PENDING"}])),
        config(rules=[{**config()["rules"][0], "required_dimensions": ["qpa", "eligibility", "deadline", "batching", "financial", "triage", "negotiation", "evidence", "approval"]}]))
    assert result.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
    assert result.pending_approvals


def test_missing_configured_approval_record_blocks_ready_status():
    policy = config(rules=[{**config()["rules"][0], "required_dimensions": [
        "qpa", "eligibility", "deadline", "batching", "financial", "triage", "negotiation", "evidence", "approval"],
        "required_approval_ids": ["legal-signoff"]}])
    result = run_py16(base(**passing_context(evidence=[{"evidence_type": "remittance", "status": "AVAILABLE", "reference": "e1"}])), policy)
    assert result.overall_status == ReadinessStatus.READY_FOR_HUMAN_REVIEW
    assert any("legal-signoff" in approval for approval in result.pending_approvals)


def test_critical_blocker_precedence_and_no_active_production_rule():
    critical_config = config(rules=[{**config()["rules"][0], "critical_blocker_dimensions": ["qpa"]}])
    blocked = run_py16(base(**passing_context(py05_qpa_result=py05("fail"))), critical_config)
    assert blocked.overall_status == ReadinessStatus.BLOCKED
    inactive = run_py16(base(**passing_context()), {"rules": [{**config()["rules"][0], "fixture_only": False, "approval_status": "draft"}]})
    assert inactive.overall_status == ReadinessStatus.UNKNOWN


def test_explicit_not_applicable_and_unconfigured_policy():
    result = run_py16(base(**passing_context(case_metadata={"dimension_applicability": {"negotiation": "NOT_APPLICABLE"}})), config())
    assert result.overall_status == ReadinessStatus.UNKNOWN
    assert next(d for d in result.dimensions if d.dimension == Dimension.NEGOTIATION).status.value == "REQUIRES_REVIEW"
    assert next(d for d in result.dimensions if d.dimension == Dimension.EVIDENCE).status.value == "UNKNOWN"
    assert run_py16(base(**passing_context()), None).overall_status == ReadinessStatus.UNKNOWN


def test_malformed_input_and_malformed_upstream_return_safe_unknown():
    invalid = run_py16({"dispute_id": "D-16", "py05_qpa_result": {"status": "impossible"}}, config())
    assert invalid.overall_status == ReadinessStatus.UNKNOWN
    malformed = run_py16(base(py07_eligibility_result={"dispute_id": "D-16", "assessment_status": "impossible"}), config())
    assert malformed.overall_status == ReadinessStatus.UNKNOWN
    assert malformed.validation_errors


def test_upstream_dispute_id_mismatch_is_a_conflict():
    mismatched = py07()
    mismatched["dispute_id"] = "D-OTHER"
    result = run_py16(base(**passing_context(py07_eligibility_result=mismatched)), config())
    assert result.overall_status == ReadinessStatus.CONFLICT
    assert next(d for d in result.dimensions if d.dimension == Dimension.ELIGIBILITY).status.value == "CONFLICT"
    assert any("does not match" in item for item in result.conflicts_and_exceptions)


def test_corrective_actions_are_ordered_and_repeated_runs_deterministic():
    payload = base(assessment_id="00000000-0000-0000-0000-000000000016", **passing_context(py08_deadline_result=py08("OVERDUE"),
                                     evidence=[{"evidence_type": "x", "status": "UNAVAILABLE"}]))
    first = run_py16(payload, config()).model_dump(mode="json")
    second = run_py16(payload, config()).model_dump(mode="json")
    assert first == second
    priorities = [a["priority"] for a in first["ordered_action_plan"]]
    assert priorities == sorted(priorities)


def test_approval_metadata_is_validated():
    result = run_py16(base(approvals=[{"approval_id": "a", "description": "approved", "status": "APPROVED"}]), config())
    assert result.overall_status == ReadinessStatus.UNKNOWN
    assert result.validation_errors
