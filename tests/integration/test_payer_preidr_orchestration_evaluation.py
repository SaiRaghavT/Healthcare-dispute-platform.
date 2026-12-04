import asyncio

from backend.app.api.preidr_workflow import _workflow_response
from backend.app.modules.payer_preidr.graph import preidr_workflow_graph


_AGENTS = tuple(f"PY-{i:02d}" for i in range(1, 17))


def test_missing_py03_result_is_rejected_before_downstream_execution(monkeypatch):
    dispute = {
        "id": "PD-ORCHESTRATION-EVAL",
        "claimId": "CLM-ORCHESTRATION-EVAL",
        "provider": "Evaluation Provider",
        "member": "Evaluation Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-10-16",
        "deadline": "2027-01-01",
        "amount": "100.00",
        "billedAmount": "500.00",
        "allowedAmount": "400.00",
        "paidAmount": "350.00",
    }
    document_result = {
        "document_type": "EOB",
        "status": "FIELDS_EXTRACTED",
        "review_required": False,
        "extracted_fields": {
            "claim_id": "CLM-ORCHESTRATION-EVAL",
            "service_date": "2026-10-15",
            "billed_amount": "500.00",
            "allowed_amount": "400.00",
            "paid_amount": "350.00",
        },
        "conflicts": [],
    }
    monkeypatch.setattr(
        preidr_workflow_graph.claim_reconciliation_agent,
        "run",
        lambda **kwargs: None,
    )
    state = {
        "workflow_id": "workflow-orchestration-evaluation",
        "organization_id": "00000000-0000-0000-0000-000000000001",
        "dispute": dispute,
        "document_result": document_result,
        "agent_status": {
            **{agent: "PENDING" for agent in _AGENTS},
            "PY-01": "COMPLETED",
            "PY-02": "COMPLETED",
        },
        "errors": [],
    }

    result = asyncio.run(
        preidr_workflow_graph.preidr_workflow_graph.ainvoke(state)
    )

    assert result["agent_status"]["PY-03"] == "FAILED"
    assert "reconciliation_result" not in result
    assert result["agent_status"]["PY-04"] == "SKIPPED"
    assert result["agent_status"]["PY-06"] == "SKIPPED"
    assert result["agent_status"]["PY-07"] == "SKIPPED"
    assert result["agent_status"]["PY-08"] == "SKIPPED"
    assert result["errors"][-1]["failure_category"] == "PERMANENT_PROCESSING"
    assert result["agent_status"]["PY-09"] == "SKIPPED"
    assert result["workflow_status"] == "PARTIAL"


def test_api_distinguishes_execution_completion_from_business_failure():
    state = {
        "workflow_id": "workflow-business-outcome-evaluation",
        "agent_status": {agent: "COMPLETED" for agent in _AGENTS},
        "errors": [],
        "dispute": {"id": "PD-BUSINESS-EVAL"},
        "document_result": {
            "status": "FIELDS_EXTRACTED",
            "review_required": False,
        },
        "reconciliation_result": {
            "status": "RECONCILED",
            "review_required": False,
        },
        "payment_validation_result": {
            "agent_id": "PY-06",
            "status": "FAILED",
            "review_required": True,
        },
        "validation_result": {
            "status": "INVALID",
            "is_valid": False,
            "review_required": True,
        },
        "qpa_validation_result": {
            "agent_id": "PY-05",
            "status": "VALIDATED",
            "review_required": False,
        },
        "eligibility_pathway_result": {
            "agent_id": "PY-07",
            "status": "ELIGIBLE",
            "review_required": False,
        },
        "deadline_compliance_result": {
            "agent_id": "PY-08",
            "status": "COMPLETED",
            "review_required": False,
        },
        "evidence_readiness_result": {
            "agent_id": "PY-09",
            "readiness_status": "REVIEW_REQUIRED",
            "review_required": True,
        },
        "communication_quality_result": {
            "communication_status": "NO_DRAFT",
            "human_review_required": False,
        },
        "similar_dispute_result": {
            "status": "INSUFFICIENT_DATA",
            "similar_disputes": [],
        },
        "batching_result": {"overall_status": "PASS", "human_review_required": False},
        "financial_exposure_result": {"status": "PASS", "human_review_required": False},
        "dispute_triage_result": {"priority_status": "CONFIGURED", "escalation_required": False, "human_review_required": False},
        "negotiation_strategy_result": {"recommendation_status": "RECOMMENDED", "escalation_required": False, "human_review_required": False},
        "idr_readiness_result": {"overall_status": "READY_FOR_NEXT_STAGE", "human_review_required": False},
    }

    finalized = asyncio.run(
        preidr_workflow_graph.preidr_workflow_graph.ainvoke(state)
    )
    response = _workflow_response(
        "workflow-business-outcome-evaluation",
        finalized,
    )

    assert finalized["workflow_status"] == "COMPLETED"
    assert response["execution_success"] is True
    assert response["business_status"] == "FAILED"
    assert response["success"] is False
    assert response["data"]["payment_validation_result"]["status"] == "FAILED"
    assert response["data"]["validation_result"]["status"] == "INVALID"
    assert (
        response["data"]["evidence_readiness_result"]["readiness_status"]
        == "REVIEW_REQUIRED"
    )
