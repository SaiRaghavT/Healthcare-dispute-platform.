"""Opt-in end-to-end claim/dispute test with self-cleaning isolated tenant rows."""

import io
import json
import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.database import get_db_connection
from backend.app.main import app


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS") != "1",
    reason="Opt-in test creates and removes rows under a newly generated test organization.",
)


def test_claim_to_formally_initiated_preidr_dispute_e2e():
    organization_id = uuid4()
    issuer = "https://claim-lifecycle-e2e.invalid"
    actor = AuthenticatedActor(
        issuer=issuer,
        subject=f"test-admin-{uuid4().hex}",
        organization_id=organization_id,
        role=Role.PAYER_ADMINISTRATOR,
    )
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: actor
    try:
        connection = get_db_connection()
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO organizations (id,name,active) VALUES (%s,%s,TRUE)",
                    (organization_id, f"CLAIM_LIFECYCLE_E2E_{organization_id.hex}"),
                )
        connection.close()

        with TestClient(app) as client:
            claim_response = client.post("/api/claims", json={
                "claim_number": f"CLM-E2E-{organization_id.hex[:10]}",
                "provider_name": "Integration Test Clinic",
                "provider_npi": "1234567893",
                "member_id": "MEM-1001",
                "service_date": "2026-10-15",
                "claim_type": "PROFESSIONAL",
                "lines": [{"line_id": "1", "procedure_code": "99213", "units": "1", "billed_amount": "1500.00", "diagnosis_codes": ["J18.9"]}],
            })
            assert claim_response.status_code == 201, claim_response.text
            claim_id = claim_response.json()["claim_id"]
            assert claim_response.json()["agent_status"]["CL-01"] == "COMPLETED"

            adjudication_response = client.post(f"/api/claims/{claim_id}/adjudicate", json={
                "decisions": [{"line_id": "1", "covered": True, "allowed_amount": "1200.00", "member_responsibility": "0.00"}],
                "reviewer_note": "Controlled integration test decision",
            })
            assert adjudication_response.status_code == 200, adjudication_response.text
            assert adjudication_response.json()["agent_status"]["CL-02"] == "COMPLETED"

            payment_response = client.post(f"/api/claims/{claim_id}/process-payment")
            assert payment_response.status_code == 200, payment_response.text
            assert payment_response.json()["payment_result"]["payment_status"] == "SIMULATED"
            assert payment_response.json()["payment_result"]["remittance"]["simulation_only"] is True

            persisted_claim = client.get(f"/api/claims/{claim_id}")
            assert persisted_claim.status_code == 200
            persisted_state = persisted_claim.json()
            assert persisted_state["claim_intake_result"]["total_billed"] == "1500.00"
            assert persisted_state["adjudication_result"]["payer_amount"] == "1200.00"
            assert persisted_state["payment_result"]["payment_amount"] == "1200.00"
            assert len(persisted_state["audit_events"]) == 5

            dispute_response = client.post(f"/api/claims/{claim_id}/initiate-dispute", json={
                "provider_formally_initiates": True,
                "reason": "Provider requests review of allowed amount.",
                "amount_in_dispute": "300.00",
                "received_date": "2026-11-01",
                "deadline": "2027-01-01",
                "assigned_reviewer": "integration-reviewer",
            })
            assert dispute_response.status_code == 201, dispute_response.text
            assert dispute_response.json()["formal_initiation_recorded"] is True

            with open("tests/fixtures/integration_eob.txt", "rb") as document:
                workflow_response = client.post(
                    "/api/payer-preidr/workflows/run",
                    data={"dispute": json.dumps({
                        "claimId": f"CLM-E2E-{organization_id.hex[:10]}",
                        "provider": "Integration Test Clinic", "member": "MEM-1001",
                        "serviceDate": "2026-10-15", "receivedDate": "2026-11-01",
                        "deadline": "2027-01-01", "assignedUser": "integration-reviewer",
                        "amount": "300.00", "billedAmount": "1500.00", "allowedAmount": "1200.00",
                        "paidAmount": "1200.00", "adjustments": "300.00", "memberResponsibility": "0.00",
                        "reason": "Provider requests review of allowed amount.",
                        "claimType": "PROFESSIONAL", "claimRecordId": claim_id,
                    })},
                    files={"file": ("integration_eob.txt", document.read(), "text/plain")},
                    headers={"Idempotency-Key": f"claim-e2e-{organization_id.hex}"},
                )
            assert workflow_response.status_code == 201, workflow_response.text
            workflow = workflow_response.json()
            assert all(status == "COMPLETED" for status in workflow["agent_status"].values())

            claims = client.get("/api/claims")
            assert claims.status_code == 200
            assert any(item["id"] == claim_id for item in claims.json()["claims"])
            disputes = client.get("/api/payer-crm/disputes")
            assert disputes.status_code == 200
            linked = next(item for item in disputes.json()["disputes"] if item["claimRecordId"] == claim_id)
            assert linked["workflowId"] == workflow["workflow_id"]
            assert linked["agentStatus"]["PY-14"] == "COMPLETED"

            review = client.post(
                f"/api/payer-preidr/workflows/{workflow['workflow_id']}/review",
                json={"action": "APPROVE", "reason": "Controlled integration test review."},
            )
            assert review.status_code == 200, review.text
            assert review.json()["human_approved"] is True
    finally:
            cleanup = get_db_connection()
            try:
                with cleanup:
                    with cleanup.cursor() as cursor:
                        cursor.execute("DELETE FROM workflow_execution_events WHERE workflow_id IN (SELECT id FROM workflow_executions WHERE organization_id=%s)", (organization_id,))
                        cursor.execute("DELETE FROM workflow_executions WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM dispute_audit_history WHERE dispute_id IN (SELECT id FROM disputes WHERE organization_id=%s)", (organization_id,))
                        cursor.execute("DELETE FROM disputes WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM claim_remittances WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM simulated_claim_payments WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM claim_adjudications WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM claim_lifecycle_events WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM claim_workflow_executions WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM claims WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM organization_memberships WHERE organization_id=%s", (organization_id,))
                        cursor.execute("DELETE FROM organizations WHERE id=%s", (organization_id,))
            finally:
                cleanup.close()
            if original is None:
                app.dependency_overrides.pop(get_current_actor, None)
            else:
                app.dependency_overrides[get_current_actor] = original
