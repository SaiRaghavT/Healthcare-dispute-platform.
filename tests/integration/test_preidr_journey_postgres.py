"""Complete Pre-IDR Engine journey PostgreSQL integration tests."""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.database import get_db_connection
from backend.app.main import app
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
from backend.app.modules.payer_preidr.repositories import workflow_repository

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS") != "1",
    reason="Opt-in test creates and removes rows under isolated test organizations.",
)


def _seed_org(org_id, name: str) -> None:
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO organizations (id, name, active)
                    VALUES (%s, %s, TRUE)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (org_id, name),
                )
    finally:
        conn.close()


def _cleanup_org(org_id) -> None:
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM crm_notifications WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM crm_negotiation_events WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM crm_dispute_cases WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM workflow_executions WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM disputes WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM claim_remittances WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM simulated_claim_payments WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM claim_adjudications WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM claim_lifecycle_events WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM claim_workflow_executions WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM claims WHERE organization_id = %s", (org_id,))
                cur.execute("DELETE FROM organizations WHERE id = %s", (org_id,))
    finally:
        conn.close()


def _seed_completed_workflow(
    org_id: str,
    dispute_id: str,
    claim_number: str,
    *,
    evidence_status: str = "READY",
) -> str:
    wf_id = str(uuid4())
    record = workflow_repository.create_or_get_execution(
        execution_id=wf_id,
        idempotency_key=f"preidr-journey-{wf_id}",
        request_hash=f"hash-{wf_id}",
        intake_payload={"claimId": claim_number, "disputeId": dispute_id},
        document_extension="pdf",
        document_content=b"%PDF-1.4 test",
        organization_id=org_id,
        audit_actor="preidr-tester",
        document_filename="eob.pdf",
    )
    claimed = workflow_repository.claim_execution(wf_id, org_id)
    lease_token = claimed["lease_token"]
    agent_status = {agent_id: "COMPLETED" for agent_id in PAYER_PREIDR_AGENT_IDS}
    workflow_state = {
        "dispute": {"id": dispute_id, "claimId": claim_number},
        "qpa_validation_result": {"status": "VALIDATED", "qpa_amount": "3800.00"},
        "payment_validation_result": {"status": "VALIDATED", "paid_amount": "3200.00"},
        "eligibility_pathway_result": {"status": "ELIGIBLE", "pathway": "FEDERAL_IDR"},
        "deadline_compliance_result": {"status": "COMPLIANT"},
        "evidence_readiness_result": {
            "readiness_status": evidence_status,
            "missing_documents": [] if evidence_status == "READY" else ["Signed EOB Attachment"],
            "available_evidence": [{"filename": "eob.pdf", "document_type": "EOB"}] if evidence_status == "READY" else [],
        },
        "idr_readiness_result": {"ready": evidence_status == "READY"},
    }
    workflow_repository.checkpoint(
        execution_id=wf_id,
        organization_id=org_id,
        lease_token=lease_token,
        stage="FINALIZE",
        agent_status=agent_status,
        errors=[],
        workflow_state=workflow_state,
        overall_status="COMPLETED",
        dispute_id=dispute_id,
    )
    return wf_id


def test_complete_preidr_journey_postgres() -> None:
    org_a = uuid4()
    org_b = uuid4()
    _seed_org(org_a, f"PreIDR Org A {org_a.hex[:8]}")
    _seed_org(org_b, f"PreIDR Org B {org_b.hex[:8]}")

    actor_a = AuthenticatedActor(
        issuer="https://test-identity.example",
        subject=f"preidr-a-{org_a.hex[:6]}",
        organization_id=org_a,
        role=Role.DISPUTE_ANALYST,
    )
    actor_b = AuthenticatedActor(
        issuer="https://test-identity.example",
        subject=f"preidr-b-{org_b.hex[:6]}",
        organization_id=org_b,
        role=Role.DISPUTE_ANALYST,
    )
    crm_actor_a = AuthenticatedActor(
        issuer="https://test-identity.example",
        subject=f"crm-a-{org_a.hex[:6]}",
        organization_id=org_a,
        role=Role.REVIEWER,
    )

    current_actor = {"value": actor_a}
    app.dependency_overrides[get_current_actor] = lambda: current_actor["value"]
    try:
        client = TestClient(app)
        today = datetime.now(timezone.utc).date()

        # 1. Failed validation: invalid claim intake (422)
        invalid_claim = client.post(
            "/api/claims",
            json={
                "claim_number": f"CLM-BAD-{org_a.hex[:6]}",
                "provider_name": "Sunrise Medical Center",
                "provider_npi": "123",
                "member_id": "MBR-BAD",
                "service_date": today.isoformat(),
                "claim_type": "PROFESSIONAL",
                "lines": [],
            },
        )
        assert invalid_claim.status_code == 422

        # 2. Successful claim intake + CL-01 validation
        agree_resp = client.post(
            "/api/claims",
            json={
                "claim_number": f"CLM-AGREE-{org_a.hex[:6]}",
                "provider_name": "Sunrise Medical Center",
                "provider_npi": "1234567893",
                "member_id": "MBR-101",
                "service_date": today.isoformat(),
                "claim_type": "PROFESSIONAL",
                "lines": [
                    {
                        "line_id": "LINE-1",
                        "procedure_code": "99213",
                        "diagnosis_codes": ["R51"],
                        "units": 1,
                        "billed_amount": "5200.00",
                    }
                ],
            },
        )
        assert agree_resp.status_code == 201, agree_resp.text
        agree_claim_id = agree_resp.json()["claim_id"]

        # Failed validation: invalid adjudication (allowed > billed -> 422)
        bad_adj = client.post(
            f"/api/claims/{agree_claim_id}/adjudicate",
            json={
                "decisions": [
                    {
                        "line_id": "LINE-1",
                        "allowed_amount": "9999.00",
                        "member_responsibility": "0.00",
                        "covered": True,
                    }
                ],
                "reviewer_note": "Invalid allowed amount",
            },
        )
        assert bad_adj.status_code == 422

        # Valid adjudication + simulated payment
        assert client.post(
            f"/api/claims/{agree_claim_id}/adjudicate",
            json={
                "decisions": [
                    {
                        "line_id": "LINE-1",
                        "allowed_amount": "3800.00",
                        "member_responsibility": "600.00",
                        "covered": True,
                    }
                ],
                "reviewer_note": "Adjudicated",
            },
        ).status_code == 200
        assert client.post(f"/api/claims/{agree_claim_id}/process-payment").status_code == 200

        # 3. Provider agreement path closes without CRM handover
        agreed = client.post(
            f"/api/claims/{agree_claim_id}/provider-agree",
            json={"notes": "Provider accepted payment."},
        )
        assert agreed.status_code == 200, agreed.text
        assert agreed.json()["claim_status"] == "CLOSED_AGREED"
        assert agreed.json()["dispute_id"] is None

        # 4. Provider dispute path
        disp_claim = client.post(
            "/api/claims",
            json={
                "claim_number": f"CLM-DISP-{org_a.hex[:6]}",
                "provider_name": "Sunrise Medical Center",
                "provider_npi": "1234567893",
                "member_id": "MBR-202",
                "service_date": today.isoformat(),
                "claim_type": "PROFESSIONAL",
                "lines": [
                    {
                        "line_id": "LINE-1",
                        "procedure_code": "99214",
                        "diagnosis_codes": ["R51"],
                        "units": 1,
                        "billed_amount": "5200.00",
                    }
                ],
            },
        )
        assert disp_claim.status_code == 201
        disp_claim_id = disp_claim.json()["claim_id"]
        assert client.post(
            f"/api/claims/{disp_claim_id}/adjudicate",
            json={
                "decisions": [
                    {
                        "line_id": "LINE-1",
                        "allowed_amount": "3800.00",
                        "member_responsibility": "600.00",
                        "covered": True,
                    }
                ],
                "reviewer_note": "Adjudicated",
            },
        ).status_code == 200
        assert client.post(f"/api/claims/{disp_claim_id}/process-payment").status_code == 200

        init_disp = client.post(
            f"/api/claims/{disp_claim_id}/initiate-dispute",
            json={
                "provider_formally_initiates": True,
                "reason": "Provider disputes allowed/paid amount.",
                "amount_in_dispute": "600.00",
                "received_date": today.isoformat(),
                "deadline": (today + timedelta(days=30)).isoformat(),
                "assigned_reviewer": "preidr_admin",
            },
        )
        assert init_disp.status_code == 201, init_disp.text
        dispute_id = init_disp.json()["dispute"]["id"]
        claim_number = init_disp.json()["dispute"]["claimId"]

        # 5. Incomplete evidence blocks handover (409)
        _seed_completed_workflow(str(org_a), dispute_id, claim_number, evidence_status="INCOMPLETE")
        blocked_handoff = client.post(
            f"/api/payer-crm/cases/{dispute_id}/handoff",
            headers={"Idempotency-Key": f"blocked-{dispute_id}"},
        )
        assert blocked_handoff.status_code == 409, blocked_handoff.text

        # 6. Complete evidence -> Successful CRM handover (200)
        wf_id = _seed_completed_workflow(str(org_a), dispute_id, claim_number, evidence_status="READY")
        wf_result = client.get(f"/api/payer-preidr/workflows/{wf_id}/result")
        assert wf_result.status_code == 200
        assert wf_result.json()["workflow_status"] == "COMPLETED"
        wf_history = client.get(f"/api/payer-preidr/workflows/{wf_id}/history")
        assert wf_history.status_code == 200

        handoff_ok = client.post(
            f"/api/payer-crm/cases/{dispute_id}/handoff",
            headers={"Idempotency-Key": f"ok-{dispute_id}"},
        )
        assert handoff_ok.status_code == 200, handoff_ok.text
        assert handoff_ok.json()["dispute"]["id"] == dispute_id

        # 7. Duplicate handover is idempotent (200, single CRM case row)
        handoff_dup = client.post(
            f"/api/payer-crm/cases/{dispute_id}/handoff",
            headers={"Idempotency-Key": f"ok-{dispute_id}"},
        )
        assert handoff_dup.status_code == 200, handoff_dup.text

        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM crm_dispute_cases WHERE organization_id = %s AND dispute_id = %s",
                    (org_a, dispute_id),
                )
                assert cur.fetchone()[0] == 1
        finally:
            conn.close()

        # CRM visibility check for CRM actor in Org A
        current_actor["value"] = crm_actor_a
        crm_case = client.get(f"/api/payer-crm/cases/{dispute_id}")
        assert crm_case.status_code == 200, crm_case.text

        # 8. Cross-tenant access denial (Org B actor receives 404 on Org A resources)
        current_actor["value"] = actor_b
        assert client.get(f"/api/claims/{disp_claim_id}").status_code == 404
        assert client.get(f"/api/payer-preidr/workflows/{wf_id}/result").status_code == 404
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/handoff",
            headers={"Idempotency-Key": f"xtenant-{dispute_id}"},
        ).status_code == 404
    finally:
        app.dependency_overrides.clear()
        _cleanup_org(org_a)
        _cleanup_org(org_b)
