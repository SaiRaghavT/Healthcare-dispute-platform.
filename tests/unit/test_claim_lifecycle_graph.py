import asyncio
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from backend.app.modules.claim_lifecycle import graph


def _state():
    return {
        "claim_id": str(uuid4()), "workflow_id": str(uuid4()),
        "organization_id": "00000000-0000-0000-0000-000000000001",
        "claim": {"claim_number": "CLM-GRAPH", "lines": [{"line_id": "1", "procedure_code": "99213", "billed_amount": "100.00"}]},
        "agent_status": {"CL-01": "PENDING", "CL-02": "PENDING", "CL-03": "PENDING"},
        "current_stage": "CL-01", "errors": [], "actor": "tester",
    }


def test_claim_graph_routes_cl01_then_cl02_and_checkpoints_without_payment():
    state = _state()
    state.update({"run_adjudication": True, "adjudication_input": {"decisions": [{"line_id": "1", "covered": True, "allowed_amount": "80.00", "member_responsibility": "10.00"}]}})
    with patch.object(graph.repository, "persist_step"), patch.object(graph.repository, "save_workflow_state"):
        result = asyncio.run(graph.claim_workflow.ainvoke(state))
    assert result["agent_status"] == {"CL-01": "COMPLETED", "CL-02": "COMPLETED", "CL-03": "PENDING"}
    assert result["workflow_status"] == "PARTIAL"
    assert "payment_result" not in result
    assert result["claim_intake_result"]["total_billed"] == Decimal("100.00")


def test_claim_graph_stops_after_invalid_cl02_and_does_not_run_cl03():
    state = _state()
    state.update({"agent_status": {"CL-01": "COMPLETED", "CL-02": "PENDING", "CL-03": "PENDING"},
                  "start_stage": "CL-02", "simulate_payment": True,
                  "adjudication_input": {"decisions": []}})
    with patch.object(graph.repository, "persist_step"), patch.object(graph.repository, "save_workflow_state"):
        result = asyncio.run(graph.claim_workflow.ainvoke(state))
    assert result["agent_status"]["CL-02"] == "FAILED"
    assert result["agent_status"]["CL-03"] == "PENDING"
    assert result["workflow_status"] == "FAILED"


def test_claim_graph_checkpoints_cl03_and_finalizes_completed():
    state = _state()
    state.update({"agent_status": {"CL-01": "COMPLETED", "CL-02": "COMPLETED", "CL-03": "PENDING"},
                  "start_stage": "CL-03", "adjudication_result": {"payer_amount": Decimal("70.00"), "line_decisions": []}})
    with patch.object(graph.repository, "persist_step") as checkpoint, patch.object(graph.repository, "save_workflow_state") as final_checkpoint:
        result = asyncio.run(graph.claim_workflow.ainvoke(state))
    assert result["agent_status"]["CL-03"] == "COMPLETED"
    assert result["workflow_status"] == "COMPLETED"
    checkpoint.assert_called_once()
    final_checkpoint.assert_called_once()
