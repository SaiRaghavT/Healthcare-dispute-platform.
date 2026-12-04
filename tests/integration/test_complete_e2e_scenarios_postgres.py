"""Phase 7 PostgreSQL integration tests for complete Pre-IDR & CRM workflow scenarios."""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.database import get_db_connection
from backend.app.main import app
from backend.app.modules.payer_crm.services import negotiation_service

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


def test_scenarios_a_c_d_e_f_g_complete_lifecycle_postgres() -> None:
    org_id = uuid4()
    _seed_org(org_id, f"Phase7 Org {org_id.hex[:8]}")

    preidr_actor = AuthenticatedActor(
        issuer="https://test-identity.example",
        subject=f"preidr-{org_id.hex[:6]}",
        organization_id=org_id,
        role=Role.DISPUTE_ANALYST,
    )
    crm_actor = AuthenticatedActor(
        issuer="https://test-identity.example",
        subject=f"crm-{org_id.hex[:6]}",
        organization_id=org_id,
        role=Role.REVIEWER,
    )
    current_actor = {"actor": preidr_actor}
    original_override = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current_actor["actor"]

    client = TestClient(app)
    try:
        # Scenario A: Provider agrees with payment -> Claim closes as CLOSED_AGREED without CRM handover
        c_agree = client.post(
            "/api/claims",
            json={
                "claim_number": f"CLM-AGREE-{org_id.hex[:6]}",
                "provider_name": "Sunrise Medical Center",
                "provider_npi": "1234567893",
                "member_id": "MBR-100",
                "service_date": "2026-08-10",
                "claim_type": "PROFESSIONAL",
                "lines": [
                    {
                        "line_id": "LINE-1",
                        "procedure_code": "99213",
                        "diagnosis_codes": ["J18.9"],
                        "billed_amount": "5200.00",
                        "units": 1,
                    }
                ],
            },
        )
        assert c_agree.status_code == 201, c_agree.text
        agree_claim_id = c_agree.json()["claim_id"]
        assert client.post(
            f"/api/claims/{agree_claim_id}/adjudicate",
            json={"decisions": [{"line_id": "LINE-1", "covered": True, "allowed_amount": "3800.00", "member_responsibility": "600.00"}]},
        ).status_code == 200
        assert client.post(f"/api/claims/{agree_claim_id}/process-payment").status_code == 200

        # Scenario F: CRM-only actor cannot trigger Pre-IDR provider-agree (403)
        current_actor["actor"] = crm_actor
        assert client.post(f"/api/claims/{agree_claim_id}/provider-agree", json={"notes": "Unauthorized"}).status_code == 403

        current_actor["actor"] = preidr_actor
        agreed_resp = client.post(
            f"/api/claims/{agree_claim_id}/provider-agree",
            json={"notes": "Provider accepted allowed payment."},
        )
        assert agreed_resp.status_code == 200, agreed_resp.text
        assert agreed_resp.json()["claim_status"] == "CLOSED_AGREED"
        assert agreed_resp.json()["dispute_id"] is None

        # Scenario C + E + F + G: Dispute intake -> Handover -> Negotiation fail -> 4-day IDR Selection -> EOB -> Outcome -> Payment -> Duplicate prevention
        intake_resp = client.post(
            "/api/payer-preidr/disputes/intake",
            json={
                "claimId": f"CLM-IDR-{org_id.hex[:6]}",
                "provider": "Sunrise Medical Center",
                "member": "MBR-200",
                "serviceDate": "2026-08-10",
                "receivedDate": "2026-08-15",
                "deadline": "2027-01-15",
                "assignedUser": preidr_actor.subject,
                "billedAmount": "5200.00",
                "allowedAmount": "3800.00",
                "paidAmount": "3200.00",
                "amount": "600.00",
                "reason": "Provider disputes payment variance",
            },
            headers={"Idempotency-Key": f"p7-intake-{org_id.hex}"},
        )
        assert intake_resp.status_code == 201, intake_resp.text
        dispute_id = intake_resp.json()["data"]["dispute"]["id"]

        # Scenario F: CRM actor cannot execute Pre-IDR handover (403)
        current_actor["actor"] = crm_actor
        assert client.post(f"/api/payer-crm/cases/{dispute_id}/handoff", headers={"Idempotency-Key": "bad-crm"}).status_code == 403

        # Pre-IDR actor hands over idempotently
        current_actor["actor"] = preidr_actor
        assert client.post(f"/api/payer-crm/cases/{dispute_id}/handoff", headers={"Idempotency-Key": "p7-ho-1"}).status_code == 200
        assert client.post(f"/api/payer-crm/cases/{dispute_id}/handoff", headers={"Idempotency-Key": "p7-ho-2"}).status_code == 200

        # Scenario F: Pre-IDR actor cannot open CRM negotiation (403)
        assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/open", json={"reason": "Should fail"}).status_code == 403

        # Switch to CRM actor
        current_actor["actor"] = crm_actor
        assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/open", json={"reason": "Start 30-day tracking"}).status_code == 200

        # Scenario F: Cannot skip straight to IDR submit before authorization (409)
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/idr/submit",
            json={"confirm_human_submission": True, "idr_reference": "IDR-SKIP", "submission_notes": "Skip attempt"},
        ).status_code == 409

        # Scenario E: Evaluate expired 30-day negotiation deadline -> emits idempotent notification -> acknowledge
        eval_res = negotiation_service.evaluate_deadlines(
            str(org_id),
            now_override=datetime.now(timezone.utc) + timedelta(days=31),
        )
        assert eval_res["expired"] >= 1
        assert eval_res["notifications_created"] >= 1
        notifs = client.get("/api/payer-crm/notifications").json()["notifications"]
        assert any(n["notificationType"] == "NEGOTIATION_DEADLINE_EXPIRED" for n in notifs)
        first_notif_id = notifs[0]["id"]
        ack = client.post(f"/api/payer-crm/notifications/{first_notif_id}/acknowledge")
        assert ack.status_code == 200
        assert ack.json()["status"] == "ACKNOWLEDGED"

        # Fail negotiation -> IDR Readiness -> Authorize -> 4-day IDR Selection -> EOB Submission -> Submit -> Outcome -> Payment
        assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/fail", json={"reason": "No agreement"}).status_code == 200
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/idr/authorize",
            json={"human_authorized": True, "authorization_reason": "Approved for IDR"},
        ).status_code == 200
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/idr/select",
            json={"idr_entity": "MAXIMUS Federal Services", "selection_notes": "Selected within 4 days"},
        ).status_code == 200
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/idr/eob",
            json={"eob_document_ref": "EOB-2026-104892.pdf", "submission_notes": "Attached certified EOB"},
        ).status_code == 200
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/idr/submit",
            json={"confirm_human_submission": True, "idr_reference": "IDR-2026-9001", "submission_notes": "Submitted"},
        ).status_code == 200
        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/idr/outcome",
            json={"outcome": "PROVIDER_PREVAILED", "determination_amount": "4200.00", "determination_notes": "Awarded"},
        ).status_code == 200

        # Scenario G: Process payment once -> 200; duplicate payment -> 409
        pay_ok = client.post(
            f"/api/payer-crm/cases/{dispute_id}/payment/process",
            json={"payment_reference": "PAY-SIM-9001", "notes": "Judgment payment"},
        )
        assert pay_ok.status_code == 200, pay_ok.text
        pay_dup = client.post(
            f"/api/payer-crm/cases/{dispute_id}/payment/process",
            json={"payment_reference": "PAY-SIM-9002", "notes": "Duplicate attempt"},
        )
        assert pay_dup.status_code == 409

        assert client.post(
            f"/api/payer-crm/cases/{dispute_id}/close",
            json={"closure_notes": "Completed after payment"},
        ).status_code == 200
    finally:
        if original_override is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original_override
        _cleanup_org(org_id)
