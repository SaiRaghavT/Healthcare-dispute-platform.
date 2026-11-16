from threading import Barrier, Lock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.payer_preidr.graph import orchestrator
from app.modules.payer_preidr.graph.orchestrator import run_payer_orchestrator
from app.modules.payer_preidr.graph.orchestrator_schemas import (
    AgentName, AgentRunStatus, OrchestratorRequest, OverallExecutionStatus,
)
from app.modules.payer_preidr.qpa_schemas import QPAValidationOutput
from app.modules.payer_preidr.agents.py05_qpa_validation import run_py05
from app.modules.payer_preidr.agents.py07_eligibility_pathway import run_py07
from app.modules.payer_preidr.agents.py08_deadline_compliance import run_py08
from app.modules.payer_preidr.agents.py11_batching import run_py11
from app.modules.payer_preidr.agents.py12_financial_exposure import run_py12
from app.modules.payer_preidr.agents.py13_dispute_triage import run_py13
from app.modules.payer_preidr.agents.py15_negotiation_strategy import run_py15
from app.modules.payer_preidr.agents.py16_idr_readiness import run_py16


DISPUTE = "00000000-0000-0000-0000-000000000101"
CLAIM = "CL-101"
CORRELATION = "orchestrator-test-101"


def request(**changes):
    payload = {
        "dispute_id": DISPUTE,
        "correlation_id": CORRELATION,
        "py05_input": {"claim": {"claim_number": CLAIM}, "observations": []},
        "py07_input": {"dispute_id": DISPUTE, "correlation_id": CORRELATION},
        "py08_input": {"dispute_id": DISPUTE, "correlation_id": CORRELATION, "events": []},
        "py11_input": {"dispute_id": DISPUTE, "correlation_id": CORRELATION,
                       "line_items": [{"line_item_id": "line-101"}]},
        "py12_input": {"dispute_id": DISPUTE, "correlation_id": CORRELATION,
                       "financials": {"currency": "USD"}, "scenarios": []},
        "py13_context": {"dispute_id": DISPUTE, "correlation_id": CORRELATION,
                         "claim_number": CLAIM},
        "py15_context": {"dispute_id": DISPUTE, "correlation_id": CORRELATION,
                         "claim_number": CLAIM},
        "py16_context": {"dispute_id": DISPUTE, "correlation_id": CORRELATION},
    }
    payload.update(changes)
    return payload


def run_five(payload):
    return {
        "PY-05": run_py05(payload.py05_input, payload.py05_config),
        "PY-07": run_py07(payload.py07_input, payload.py07_config),
        "PY-08": run_py08(payload.py08_input, payload.py08_config),
        "PY-11": run_py11(payload.py11_input, payload.py11_config),
        "PY-12": run_py12(payload.py12_input, payload.py12_config),
    }


def test_successful_eight_agent_execution_transfers_typed_results(monkeypatch):
    received = {}
    lock = Lock()
    actual_py13, actual_py15, actual_py16 = run_py13, run_py15, run_py16

    def spy13(payload, config=None):
        with lock:
            received["py13"] = payload
        return actual_py13(payload, config)

    def spy15(payload, config=None):
        with lock:
            received["py15"] = payload
        return actual_py15(payload, config)

    def spy16(payload, config=None):
        with lock:
            received["py16"] = payload
        return actual_py16(payload, config)

    monkeypatch.setattr(orchestrator, "run_py13", spy13)
    monkeypatch.setattr(orchestrator, "run_py15", spy15)
    monkeypatch.setattr(orchestrator, "run_py16", spy16)
    result = run_payer_orchestrator(request())

    assert result.overall_execution_status == OverallExecutionStatus.COMPLETED
    assert all(getattr(result, key) is not None for key in (
        "py05_result", "py07_result", "py08_result", "py11_result", "py12_result",
        "py13_result", "py15_result", "py16_result"))
    assert all(isinstance(received["py13"].__getattribute__(field), model) for field, model in (
        ("py05_qpa_context", type(result.py05_result)), ("py07_eligibility_context", type(result.py07_result)),
        ("py08_deadline_context", type(result.py08_result)), ("py11_batching_context", type(result.py11_result)),
        ("py12_financial_context", type(result.py12_result))))
    assert received["py15"].py13_triage_context == result.py13_result
    assert received["py15"].py05_qpa_context == result.py05_result
    assert received["py15"].py07_eligibility_context == result.py07_result
    assert received["py15"].py08_deadline_context == result.py08_result
    assert received["py15"].py11_batching_context == result.py11_result
    assert received["py15"].py12_financial_context == result.py12_result
    assert received["py16"].py05_qpa_result == result.py05_result
    assert received["py16"].py07_eligibility_result == result.py07_result
    assert received["py16"].py08_deadline_result == result.py08_result
    assert received["py16"].py11_batching_result == result.py11_result
    assert received["py16"].py12_financial_result == result.py12_result
    assert received["py16"].py13_triage_result == result.py13_result
    assert received["py16"].py15_negotiation_result == result.py15_result
    assert result.correlation_id == CORRELATION
    assert result.human_review_required
    assert result.is_submission_authorization is False
    assert result.is_legal_determination is False


def test_initial_five_are_dispatched_in_parallel_then_joined(monkeypatch):
    barrier = Barrier(5)
    started = []
    lock = Lock()
    originals = {"py05": run_py05, "py07": run_py07, "py08": run_py08,
                 "py11": run_py11, "py12": run_py12}

    def wrap(name):
        function = originals[name]
        def inner(payload, config=None):
            with lock:
                started.append(name)
            barrier.wait(timeout=5)
            return function(payload, config)
        return inner

    for name in originals:
        monkeypatch.setattr(orchestrator, f"run_{name}", wrap(name))
    result = run_payer_orchestrator(request())
    assert set(started) == set(originals)
    assert result.py13_result is not None
    assert result.py15_result is not None
    assert result.py16_result is not None


@pytest.mark.parametrize("status", ["UNKNOWN", "CONFLICT"])
def test_valid_unknown_and_conflict_results_are_preserved_and_routed(status, monkeypatch):
    if status == "UNKNOWN":
        result = run_payer_orchestrator(request())
        assert result.py05_result.status == "unknown"
        assert result.py13_result is not None
        assert result.py15_result is not None
        assert result.py16_result is not None
        assert result.human_review_required
    else:
        original = run_py05
        def conflict(payload, config=None):
            return QPAValidationOutput(status="conflict", claim_number=CLAIM,
                findings=[], human_review_required=True)
        monkeypatch.setattr(orchestrator, "run_py05", conflict)
        result = run_payer_orchestrator(request())
        assert result.py05_result.status == "conflict"
        assert result.py13_result is not None
        assert result.py15_result is not None
        assert result.py16_result is not None
        assert result.human_review_required
        assert not result.agent_errors


def test_py05_typed_input_and_claim_number_identity_are_checked(monkeypatch):
    seen = {}
    original = run_py05
    def spy(payload, config=None):
        seen["payload_type"] = type(payload)
        return original(payload, config)
    monkeypatch.setattr(orchestrator, "run_py05", spy)
    result = run_payer_orchestrator(request())
    assert seen["payload_type"].__name__ == "QPAValidationInput"
    assert result.py05_result.claim_number == CLAIM

    monkeypatch.setattr(orchestrator, "run_py05", lambda payload, config=None:
        QPAValidationOutput(status="pass", claim_number="OTHER", validated_qpa="10"))
    mismatch = run_payer_orchestrator(request())
    assert mismatch.py05_result is None
    assert any(error.category == AgentRunStatus.IDENTITY_MISMATCH for error in mismatch.agent_errors)
    assert mismatch.py13_result is None


def test_initial_exception_preserves_successful_independent_results_and_skips_dependents(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("secret implementation detail")
    monkeypatch.setattr(orchestrator, "run_py08", fail)
    result = run_payer_orchestrator(request())
    assert result.overall_execution_status == OverallExecutionStatus.PARTIAL
    assert result.py05_result is not None
    assert result.py07_result is not None
    assert result.py08_result is None
    assert result.py11_result is not None
    assert result.py12_result is not None
    assert result.py13_result is result.py15_result is result.py16_result is None
    assert "secret implementation detail" not in " ".join(error.message for error in result.agent_errors)
    assert any(error.category == AgentRunStatus.EXECUTION_EXCEPTION for error in result.agent_errors)
    assert result.human_review_required


@pytest.mark.parametrize("bad_result,expected", [
    (None, AgentRunStatus.MISSING_RESULT),
    ({"not": "a QPA response"}, AgentRunStatus.INVALID_RESPONSE),
])
def test_missing_or_invalid_upstream_output_blocks_downstream(bad_result, expected, monkeypatch):
    monkeypatch.setattr(orchestrator, "run_py05", lambda *args, **kwargs: bad_result)
    result = run_payer_orchestrator(request())
    py05_meta = next(item for item in result.agent_execution if item.agent == AgentName.PY05)
    assert py05_meta.status == expected
    assert result.py07_result is not None
    assert result.py13_result is result.py15_result is result.py16_result is None
    assert result.human_review_required


def test_agent_safe_validation_response_is_not_treated_as_valid_unknown(monkeypatch):
    invalid = EligibilityAssessmentResponse_for_test(validation_errors=["input_invalid"])
    monkeypatch.setattr(orchestrator, "run_py07", lambda *args, **kwargs: invalid)
    result = run_payer_orchestrator(request())
    assert result.py07_result is not None
    meta = next(item for item in result.agent_execution if item.agent == AgentName.PY07)
    assert meta.status == AgentRunStatus.VALIDATION_FAILURE
    assert result.py13_result is None
    assert result.human_review_required


def test_input_dispute_mismatch_is_reported_and_not_run():
    payload = request(py08_input={"dispute_id": "OTHER", "events": []})
    result = run_payer_orchestrator(payload)
    assert result.py08_result is None
    assert any(error.code == "request_dispute_id_mismatch" for error in result.agent_errors)
    assert result.py13_result is None


def test_mismatched_upstream_response_identity_is_rejected(monkeypatch):
    original = run_py07
    def mismatched(payload, config=None):
        response = original(payload, config)
        return response.model_copy(update={"dispute_id": "OTHER"})
    monkeypatch.setattr(orchestrator, "run_py07", mismatched)
    result = run_payer_orchestrator(request())
    assert result.py07_result is None
    assert any(error.code == "response_identity_mismatch" and error.agent == AgentName.PY07
               for error in result.agent_errors)
    assert result.py13_result is None
    assert result.py05_result is not None and result.py08_result is not None


def test_mismatched_upstream_correlation_id_is_rejected(monkeypatch):
    original = run_py08
    def mismatched(payload, config=None):
        response = original(payload, config)
        return response.model_copy(update={"correlation_id": "other-correlation"})
    monkeypatch.setattr(orchestrator, "run_py08", mismatched)
    result = run_payer_orchestrator(request())
    assert result.py08_result is None
    assert any(error.code == "response_identity_mismatch" and error.agent == AgentName.PY08
               for error in result.agent_errors)
    assert result.py13_result is None


def test_downstream_identity_mismatch_stops_later_agents(monkeypatch):
    payload = request(py13_context={"dispute_id": "OTHER", "correlation_id": CORRELATION})
    result = run_payer_orchestrator(payload)
    assert all(getattr(result, f"py{name}_result") is not None for name in ("05", "07", "08", "11", "12"))
    assert result.py13_result is None
    assert result.py15_result is result.py16_result is None
    assert any(error.category == AgentRunStatus.IDENTITY_MISMATCH for error in result.agent_errors)


@pytest.mark.parametrize("agent,expected_results", [
    ("py13", (False, False, False)),
    ("py15", (True, False, False)),
])
def test_downstream_missing_result_stops_only_dependent_agents(agent, expected_results, monkeypatch):
    monkeypatch.setattr(orchestrator, f"run_{agent}", lambda *args, **kwargs: None)
    result = run_payer_orchestrator(request())
    observed = (result.py13_result is not None, result.py15_result is not None, result.py16_result is not None)
    assert observed == expected_results
    assert result.overall_execution_status == OverallExecutionStatus.PARTIAL
    assert result.human_review_required


def test_correlation_id_is_propagated_to_all_requests(monkeypatch):
    seen = {}
    original = run_py07
    def spy(payload, config=None):
        seen["corr"] = payload.correlation_id
        return original(payload, config)
    monkeypatch.setattr(orchestrator, "run_py07", spy)
    payload = request(py07_input={"dispute_id": DISPUTE, "correlation_id": "different"})
    result = run_payer_orchestrator(payload)
    assert seen["corr"] == CORRELATION
    assert result.correlation_id == CORRELATION


def EligibilityAssessmentResponse_for_test(validation_errors):
    # Valid typed safe-error shape returned by PY-07's public boundary.
    return {
        "dispute_id": DISPUTE, "assessment_id": str(uuid4()), "correlation_id": CORRELATION,
        "assessment_status": "UNKNOWN", "potential_federal_idr_eligibility": None,
        "human_review_required": True, "findings": [], "rule_references": [],
        "missing_information": [], "conflicting_information": [], "review_reason_codes": ["invalid"],
        "ruleset_version": "py07-empty-production-v1", "validation_errors": validation_errors,
    }
