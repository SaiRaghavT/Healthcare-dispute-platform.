"""Integration tests for newly imported source agents (PY-11, PY-12, PY-13, PY-15, PY-16)."""

import asyncio
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.main import app
from backend.app.modules.payer_crm.services.handoff_service import build_handoff_payload
from backend.app.modules.payer_preidr.agent_registry import (
    PAYER_PREIDR_AGENT_IDS,
    PAYER_PREIDR_NODE_BY_AGENT,
)
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph as workflow


TENANT_A = UUID("00000000-0000-0000-0000-000000000001")


def test_registry_contains_all_sixteen_agents():
    expected = tuple(f"PY-{i:02d}" for i in range(1, 17))
    assert PAYER_PREIDR_AGENT_IDS == expected
    assert set(PAYER_PREIDR_NODE_BY_AGENT.keys()) == set(expected)


def test_tail_agents_workflow_recovery_and_crm_handoff():
    dispute = {
        "id": "PD-TAIL-100",
        "claimId": "CLM-TAIL-100",
        "provider": "Metro General Hospital",
        "member": "MEM-100",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-11-01",
        "deadline": "2027-01-01",
        "amount": "500.00",
        "billedAmount": "1500.00",
        "allowedAmount": "1200.00",
        "paidAmount": "1000.00",
        "status": "Open",
    }
    state = {
        "workflow_id": "wf-tail-16",
        "organization_id": str(TENANT_A),
        "dispute": dispute,
        "document_result": {"document_type": "EOB", "status": "FIELDS_EXTRACTED", "review_required": False},
        "reconciliation_result": {"status": "RECONCILED", "review_required": False, "comparisons": {}, "summary": {}},
        "validation_result": {"status": "VALID", "is_valid": True, "review_required": False, "summary": {}, "issues": []},
        "qpa_validation_result": {"agent_id": "PY-05", "status": "VALIDATED", "validated_qpa": "1200.00", "review_required": False},
        "payment_validation_result": {"agent_id": "PY-06", "status": "PASSED", "review_required": False},
        "eligibility_pathway_result": {
            "agent_id": "PY-07",
            "status": "ELIGIBLE",
            "selected_pathway": "FEDERAL_IDR",
            "federal_idr_eligibility": "ELIGIBLE",
            "review_required": False,
        },
        "deadline_compliance_result": {
            "agent_id": "PY-08",
            "status": "COMPLETED",
            "selected_pathway": "FEDERAL_IDR",
            "deadlines": [],
            "review_required": False,
        },
        "evidence_readiness_result": {
            "agent_id": "PY-09",
            "readiness_status": "READY",
            "review_required": False,
            "available_evidence": [{"document_type": "EOB", "filename": "eob.txt"}],
            "missing_evidence": [],
        },
        "communication_quality_result": {
            "agent_id": "PY-10",
            "communication_status": "NO_DRAFT",
            "human_review_required": False,
        },
        "similar_dispute_result": {
            "agent_id": "PY-14",
            "status": "INSUFFICIENT_DATA",
            "similar_disputes": [],
        },
        "agent_status": {
            **{f"PY-{i:02d}": "COMPLETED" for i in range(1, 11)},
            "PY-14": "COMPLETED",
            "PY-11": "PENDING",
            "PY-12": "PENDING",
            "PY-13": "PENDING",
            "PY-15": "PENDING",
            "PY-16": "PENDING",
        },
        "errors": [],
    }
    with (
        patch.object(workflow, "run_py08", side_effect=AssertionError("PY-08 must not rerun")),
        patch.object(workflow, "run_py14", side_effect=AssertionError("PY-14 must not rerun")),
    ):
        result = asyncio.run(workflow.preidr_workflow_graph.ainvoke(state))

    assert result["workflow_status"] == "COMPLETED"
    for agent_id in ("PY-11", "PY-12", "PY-13", "PY-15", "PY-16"):
        assert result["agent_status"][agent_id] == "COMPLETED"

    handoff = build_handoff_payload(
        handoff_id=str(uuid4()),
        dispute=dispute,
        organization_id=str(TENANT_A),
        payer_name="Alpha Health",
        source_event="WORKFLOW_FINALIZE",
        workflow_execution_id=result["workflow_id"],
        workflow_state=result,
        agent_status=result["agent_status"],
        workflow_status=result["workflow_status"],
    )
    assert handoff.provenance.unimplemented_agent_ids == []
    assert handoff.outputs.py11_batching is not None
    assert handoff.outputs.py12_financial_exposure is not None
    assert handoff.outputs.py13_dispute_triage is not None
    assert handoff.outputs.py15_negotiation_strategy is not None
    assert handoff.outputs.py16_idr_readiness is not None


def test_source_agent_standalone_apis_and_rbac():
    client = TestClient(app)
    app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
        issuer="https://test.example",
        subject="auditor-1",
        organization_id=TENANT_A,
        role=Role.READ_ONLY_AUDITOR,
    )
    try:
        for url in (
            "/api/payer-preidr/batching/run",
            "/api/payer-preidr/financial-exposure/run",
            "/api/payer-preidr/triage/run",
            "/api/payer-preidr/negotiation-strategy/run",
            "/api/payer-preidr/idr-readiness/run",
        ):
            assert client.post(url, json={"dispute_id": "PD-1"}).status_code == 403

        app.dependency_overrides[get_current_actor] = lambda: AuthenticatedActor(
            issuer="https://test.example",
            subject="reviewer-1",
            organization_id=TENANT_A,
            role=Role.REVIEWER,
        )
        r11 = client.post(
            "/api/payer-preidr/batching/run",
            json={"dispute_id": "PD-1", "line_items": [{"line_item_id": "L1"}]},
        )
        assert r11.status_code == 200
        assert r11.json()["data"]["dispute_id"] == "PD-1"

        r12 = client.post(
            "/api/payer-preidr/financial-exposure/run",
            json={"dispute_id": "PD-1", "financials": {"currency": "USD", "disputed_amount": "500.00"}},
        )
        assert r12.status_code == 200
        assert r12.json()["data"]["dispute_id"] == "PD-1"

        r13 = client.post("/api/payer-preidr/triage/run", json={"dispute_id": "PD-1"})
        assert r13.status_code == 200
        assert r13.json()["data"]["dispute_id"] == "PD-1"

        r15 = client.post("/api/payer-preidr/negotiation-strategy/run", json={"dispute_id": "PD-1"})
        assert r15.status_code == 200
        assert r15.json()["data"]["dispute_id"] == "PD-1"

        r16 = client.post("/api/payer-preidr/idr-readiness/run", json={"dispute_id": "PD-1"})
        assert r16.status_code == 200
        assert r16.json()["data"]["dispute_id"] == "PD-1"
    finally:
        app.dependency_overrides.pop(get_current_actor, None)
