from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.main import app


def _claim_payload():
    return {
        "claim_number": "CLM-API-101", "provider_name": "Example Clinic",
        "provider_npi": "1234567890", "member_id": "MEM-101",
        "service_date": "2026-10-15", "claim_type": "PROFESSIONAL",
        "lines": [{"line_id": "1", "procedure_code": "99213", "units": "1", "billed_amount": "100.00", "diagnosis_codes": ["R51"]}],
    }


def test_claim_submission_validates_schema_and_runs_cl01():
    claim_id, workflow_id = str(uuid4()), str(uuid4())
    with patch("backend.app.api.claims.repository.create_claim", return_value=(claim_id, workflow_id)) as create, \
         patch("backend.app.api.claims.claim_workflow.ainvoke", new=AsyncMock(return_value={
             "agent_status": {"CL-01": "COMPLETED", "CL-02": "PENDING", "CL-03": "PENDING"},
             "claim_intake_result": {"agent_id": "CL-01", "status": "VALIDATED"},
             "workflow_status": "PARTIAL",
         })) as invoke:
        response = TestClient(app).post("/api/claims", json=_claim_payload())
    assert response.status_code == 201
    assert response.json()["claim_id"] == claim_id
    assert response.json()["agent_status"]["CL-01"] == "COMPLETED"
    create.assert_called_once()
    invoke.assert_awaited_once()


def test_claim_submission_rejects_invalid_provider_npi():
    payload = _claim_payload()
    payload["provider_npi"] = "123"
    response = TestClient(app).post("/api/claims", json=payload)
    assert response.status_code == 422


def test_formal_dispute_initiation_requires_explicit_provider_confirmation():
    response = TestClient(app).post(
        f"/api/claims/{uuid4()}/initiate-dispute",
        json={
            "provider_formally_initiates": False,
            "reason": "Payment amount review",
            "amount_in_dispute": "25.00",
            "received_date": "2026-11-01",
            "deadline": "2027-01-01",
            "assigned_reviewer": "reviewer-1",
        },
    )
    assert response.status_code == 400
    assert "formal initiation" in response.json()["detail"].lower()
