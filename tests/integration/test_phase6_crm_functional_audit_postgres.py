"""Phase 6 comprehensive CRM functional, multi-role RBAC, tenant isolation, and IDR-branch Postgres audit."""

from __future__ import annotations

import json
import os
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from backend.app.core.authorization import (
    AuthenticatedActor,
    Permission,
    ROLE_PERMISSIONS,
    Role,
    get_current_actor,
)
from backend.app.core.database import get_db_connection
from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.main import app


@pytest.fixture(autouse=True)
def _mock_ai_for_phase6(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS") != "1"
    and os.getenv("RUN_PAYER_PREIDR_POSTGRES_TESTS") != "1",
    reason="Set RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS=1 or RUN_PAYER_PREIDR_POSTGRES_TESTS=1 to run Postgres audit.",
)


def _create_org(prefix: str) -> UUID:
    org_id = uuid4()
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO organizations (id, name, active) VALUES (%s, %s, TRUE)",
                    (org_id, f"{prefix}_{org_id.hex[:8]}"),
                )
    finally:
        conn.close()
    return org_id


def _cleanup_org(org_id: UUID) -> None:
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM rule_configuration_audit_events WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM tenant_rule_configurations WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM crm_negotiation_events WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM crm_dispute_cases WHERE organization_id=%s", (org_id,))
                cur.execute(
                    "DELETE FROM workflow_execution_events WHERE workflow_id IN (SELECT id FROM workflow_executions WHERE organization_id=%s)",
                    (org_id,),
                )
                cur.execute("DELETE FROM workflow_executions WHERE organization_id=%s", (org_id,))
                cur.execute(
                    "DELETE FROM dispute_audit_history WHERE dispute_id IN (SELECT id FROM disputes WHERE organization_id=%s)",
                    (org_id,),
                )
                cur.execute("DELETE FROM disputes WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM claim_remittances WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM simulated_claim_payments WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM claim_adjudications WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM claim_lifecycle_events WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM claim_workflow_executions WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM claims WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM organization_memberships WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM organizations WHERE id=%s", (org_id,))
    finally:
        conn.close()


def test_phase6_all_roles_rbac_idr_escalation_gates_and_tenant_isolation_postgres():
    """Verify every Role in authorization.py, /me context, human IDR gates, and cross-tenant isolation."""
    org_a = _create_org("P6_AUDIT_A")
    org_b = _create_org("P6_AUDIT_B")

    actors = {
        role: AuthenticatedActor(
            issuer="https://phase6-audit.invalid",
            subject=f"p6-{role.value.lower()}",
            organization_id=org_a,
            role=role,
        )
        for role in Role
    }
    admin_b = AuthenticatedActor(
        issuer="https://phase6-audit.invalid",
        subject="p6-admin-b",
        organization_id=org_b,
        role=Role.PAYER_ADMINISTRATOR,
    )
    current = [actors[Role.PAYER_ADMINISTRATOR]]
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current[0]

    try:
        with TestClient(app) as client:
            # 1. Verify /api/payer-crm/me across all 4 registered roles
            for role in Role:
                current[0] = actors[role]
                me = client.get("/api/payer-crm/me")
                assert me.status_code == 200
                body = me.json()
                assert body["role"] == role.value
                assert body["organization_id"] == str(org_a)
                assert set(body["permissions"]) == {p.value for p in ROLE_PERMISSIONS[role]}

            # 2. Admin activates 10 SYNTHETIC_DEMO rules
            current[0] = actors[Role.PAYER_ADMINISTRATOR]
            assert client.post("/api/payer-crm/rule-configurations/onboarding/demo-bundle").status_code == 200

            # 3. Claim intake via DISPUTE_ANALYST -> Claim does NOT auto-become a dispute across CL-01..CL-03
            current[0] = actors[Role.DISPUTE_ANALYST]
            claim_num = f"CLM-P6-{org_a.hex[:8]}"
            sub = client.post(
                "/api/claims",
                json={
                    "claim_number": claim_num,
                    "provider_name": "Phase 6 Audit Clinic",
                    "provider_npi": "1234567893",
                    "member_id": "MEM-P6-01",
                    "service_date": "2026-10-15",
                    "claim_type": "PROFESSIONAL",
                    "lines": [{"line_id": "1", "procedure_code": "99285", "units": "1", "billed_amount": "2000.00", "diagnosis_codes": ["J18.9"]}],
                },
            )
            assert sub.status_code == 201, sub.text
            claim_id = sub.json()["claim_id"]

            # Reviewer & Read-Only Auditor cannot adjudicate or simulate payments
            for blocked_role in (Role.REVIEWER, Role.READ_ONLY_AUDITOR):
                current[0] = actors[blocked_role]
                assert client.post(
                    f"/api/claims/{claim_id}/adjudicate",
                    json={"decisions": [{"line_id": "1", "covered": True, "allowed_amount": "1200.00", "member_responsibility": "0.00"}]},
                ).status_code == 403

            current[0] = actors[Role.DISPUTE_ANALYST]
            assert client.post(
                f"/api/claims/{claim_id}/adjudicate",
                json={"decisions": [{"line_id": "1", "covered": True, "allowed_amount": "1200.00", "member_responsibility": "0.00"}]},
            ).status_code == 200
            assert client.post(f"/api/claims/{claim_id}/process-payment").status_code == 200
            assert client.get("/api/payer-crm/disputes").json()["disputes"] == []

            # 4. Formal dispute initiation requires provider_formally_initiates=True & DISPUTE_ANALYST/ADMIN
            current[0] = actors[Role.REVIEWER]
            assert client.post(
                f"/api/claims/{claim_id}/initiate-dispute",
                json={"provider_formally_initiates": True, "reason": "Blocked reviewer initiation", "amount_in_dispute": "800.00", "received_date": "2026-11-01", "deadline": "2027-02-01", "assigned_reviewer": "Rev"},
            ).status_code == 403

            current[0] = actors[Role.DISPUTE_ANALYST]
            assert client.post(
                f"/api/claims/{claim_id}/initiate-dispute",
                json={"provider_formally_initiates": False, "reason": "Must fail", "amount_in_dispute": "800.00", "received_date": "2026-11-01", "deadline": "2027-02-01", "assigned_reviewer": "Rev"},
            ).status_code == 400

            disp = client.post(
                f"/api/claims/{claim_id}/initiate-dispute",
                json={"provider_formally_initiates": True, "reason": "Formal OON dispute under audit", "amount_in_dispute": "800.00", "received_date": "2026-11-01", "deadline": "2027-02-01", "assigned_reviewer": "Reviewer-P6"},
            )
            assert disp.status_code == 201, disp.text
            dispute_id = disp.json()["dispute"]["id"]

            # Duplicate initiation rejected (409)
            assert client.post(
                f"/api/claims/{claim_id}/initiate-dispute",
                json={"provider_formally_initiates": True, "reason": "Duplicate dispute", "amount_in_dispute": "800.00", "received_date": "2026-11-01", "deadline": "2027-02-01", "assigned_reviewer": "Reviewer-P6"},
            ).status_code == 409

            # 5. Analyst triggers PY-01..PY-16 workflow
            eob = (
                f"EXPLANATION OF BENEFITS (EOB)\nClaim Number: {claim_num}\nMember ID: MEM-P6-01\n"
                "Provider NPI: 1234567893\nDate of Service: 2026-10-15\nBilled Amount: $2000.00\n"
                "Allowed Amount: $1200.00\nPaid Amount: $1200.00\nDiagnosis Code: J18.9\nProcedure Code: 99285\n"
            ).encode("utf-8")
            wf = client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": json.dumps({
                        "id": dispute_id,
                        "claimId": claim_num, "claimRecordId": claim_id, "provider": "Phase 6 Audit Clinic",
                        "member": "MEM-P6-01", "serviceDate": "2026-10-15", "receivedDate": "2026-11-01",
                        "assignedUser": "Reviewer-P6", "deadline": "2027-02-01", "amount": "800.00",
                        "billedAmount": "2000.00", "allowedAmount": "1200.00", "paidAmount": "1200.00",
                        "reason": "Formal OON dispute under audit", "claimType": "PROFESSIONAL",
                    }),
                    "eligibility_input": json.dumps({"payer": "Tenant A", "plan_type": "ERISA_SELF_FUNDED", "dispute_type": "OUT_OF_NETWORK_PAYMENT"}),
                    "qpa_input": json.dumps({
                        "supplied_qpa": "1200.00",
                        "plan_id": "PLAN-P6",
                        "procedure_codes": ["99285"],
                        "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                        "calculation_inputs": {"median_contracted_rate_2019": "1000.00", "cpi_u_index_factor": "1.20"},
                    }),
                    "deadline_input": json.dumps({"as_of": "2026-11-05"}),
                },
                files={"file": ("eob.txt", eob, "text/plain")},
                headers={"Idempotency-Key": f"p6-audit-{org_a.hex}"},
            )
            assert wf.status_code == 201, wf.text
            wf_id = wf.json()["workflow_id"]

            # 6. Reviewer lifecycle + RBAC matrix
            current[0] = actors[Role.DISPUTE_ANALYST]
            assert client.post(f"/api/payer-preidr/workflows/{wf_id}/review", json={"action": "APPROVE", "reason": "Analyst blocked"}).status_code == 403
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/open", json={"reason": "Analyst blocked"}).status_code == 403
            # Explicit handover by Pre-IDR specialist before CRM access
            ho = client.post(f"/api/payer-crm/cases/{dispute_id}/handoff", headers={"Idempotency-Key": f"p6-ho-{org_a.hex}"})
            assert ho.status_code == 200, ho.text

            current[0] = actors[Role.READ_ONLY_AUDITOR]
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/communications", json={"party": "PAYER", "channel": "PORTAL", "message": "Auditor blocked"}).status_code == 403

            current[0] = actors[Role.REVIEWER]
            assert client.post(f"/api/payer-preidr/workflows/{wf_id}/review", json={"action": "APPROVE", "reason": "Reviewer approved Pre-IDR"}).status_code == 200
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/open", json={"reason": "Reviewer opens negotiation"}).status_code == 200
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "PAYER_OFFER", "amount": "1400.00", "notes": "Payer offer"},
            ).status_code == 200

            # DISPUTE_ANALYST (Pre-IDR only) is denied CRM negotiation actions (403); PAYER_ADMINISTRATOR can record counteroffers
            current[0] = actors[Role.DISPUTE_ANALYST]
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "PAYER_COUNTEROFFER", "amount": "1450.00", "notes": "Must fail"},
            ).status_code == 403
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "PROVIDER_COUNTEROFFER", "amount": "1750.00", "notes": "Analyst blocked from CRM"},
            ).status_code == 403
            current[0] = actors[Role.PAYER_ADMINISTRATOR]
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "PROVIDER_COUNTEROFFER", "amount": "1750.00", "notes": "Provider countered"},
            ).status_code == 200
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/communications",
                json={"party": "PROVIDER", "channel": "PORTAL", "message": "Provider requested IDR review."},
            ).status_code == 200

            # 7. Fail negotiation -> test strict human IDR gates -> Submit -> Outcome -> Close
            current[0] = actors[Role.REVIEWER]
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/fail", json={"reason": "Deadlock; escalate to IDR"}).status_code == 200

            # Cannot submit IDR before authorization (409)
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/submit",
                json={"confirm_human_submission": True, "idr_reference": "PRE-AUTH-BLOCKED", "submission_notes": "Must fail"},
            ).status_code == 409
            # Cannot authorize with human_authorized=False (409)
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/authorize",
                json={"human_authorized": False, "authorization_reason": "Must fail"},
            ).status_code == 409

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/authorize",
                json={"human_authorized": True, "authorization_reason": "Human reviewer verified readiness."},
            ).status_code == 200
            # Cannot submit with confirm_human_submission=False (409)
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/submit",
                json={"confirm_human_submission": False, "idr_reference": "IDR-REF-NO", "submission_notes": "Must fail"},
            ).status_code == 409
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/submit",
                json={"confirm_human_submission": True, "idr_reference": "FED-IDR-P6-001", "submission_notes": "Filed via human portal"},
            ).status_code == 200
            # Cannot close prior to outcome (409)
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/close", json={"closure_notes": "Too early"}).status_code == 409

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/outcome",
                json={"outcome": "SPLIT", "determination_amount": "1550.00", "determination_notes": "IDRE decision issued"},
            ).status_code == 200
            closed = client.post(f"/api/payer-crm/cases/{dispute_id}/close", json={"closure_notes": "Finalized after IDR outcome"})
            assert closed.status_code == 200
            assert closed.json()["case"]["handoffStatus"] == "CLOSED"

            # 8. Tenant B strict cross-tenant isolation across claims, disputes, workflows, cases & rules
            current[0] = admin_b
            assert client.get(f"/api/claims/{claim_id}").status_code == 404
            assert client.get(f"/api/payer-preidr/workflows/{wf_id}/result").status_code == 404
            assert client.get(f"/api/payer-crm/cases/{dispute_id}").status_code == 404
            assert client.get("/api/claims").json()["claims"] == []
            assert client.get("/api/payer-crm/cases").json()["cases"] == []
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original
        _cleanup_org(org_a)
        _cleanup_org(org_b)
