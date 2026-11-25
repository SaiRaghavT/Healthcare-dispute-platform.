"""PostgreSQL integration tests for Pre-IDR -> CRM handoff and Negotiation/IDR lifecycle."""

import json
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.database import get_db_connection
from backend.app.main import app


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS") != "1",
    reason="Opt-in test creates and removes rows under isolated test organizations.",
)


def _create_org(name_prefix: str):
    org_id = uuid4()
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO organizations (id, name, active) VALUES (%s, %s, TRUE)",
                    (org_id, f"{name_prefix}_{org_id.hex}"),
                )
    finally:
        conn.close()
    return org_id


def _cleanup_org(org_id):
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM crm_negotiation_events WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM crm_dispute_cases WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM workflow_execution_events WHERE workflow_id IN (SELECT id FROM workflow_executions WHERE organization_id=%s)", (org_id,))
                cur.execute("DELETE FROM workflow_executions WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM dispute_audit_history WHERE dispute_id IN (SELECT id FROM disputes WHERE organization_id=%s)", (org_id,))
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


def test_py01_to_crm_handoff_settlement_and_tenant_isolation_postgres():
    org_a = _create_org("CRM_HANDOFF_IT_A")
    org_b = _create_org("CRM_HANDOFF_IT_B")
    current_actor = AuthenticatedActor(
        issuer="https://crm-it.invalid",
        subject=f"admin-a-{uuid4().hex[:8]}",
        organization_id=org_a,
        role=Role.PAYER_ADMINISTRATOR,
    )
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current_actor

    try:
        with TestClient(app) as client:
            # 1. CL-01 -> CL-02 -> CL-03 claim lifecycle
            claim_num = f"CLM-CRM-{org_a.hex[:8]}"
            claim_resp = client.post("/api/claims", json={
                "claim_number": claim_num,
                "provider_name": "CRM Integration Clinic",
                "provider_npi": "1234567893",
                "member_id": "MEM-CRM-1",
                "service_date": "2026-10-15",
                "claim_type": "PROFESSIONAL",
                "lines": [{"line_id": "1", "procedure_code": "99213", "units": "1", "billed_amount": "1500.00", "diagnosis_codes": ["J18.9"]}],
            })
            assert claim_resp.status_code == 201, claim_resp.text
            claim_id = claim_resp.json()["claim_id"]

            adj_resp = client.post(f"/api/claims/{claim_id}/adjudicate", json={
                "decisions": [{"line_id": "1", "covered": True, "allowed_amount": "1200.00", "member_responsibility": "0.00"}],
                "reviewer_note": "Adjudicated for CRM handoff test",
            })
            assert adj_resp.status_code == 200
            pay_resp = client.post(f"/api/claims/{claim_id}/process-payment")
            assert pay_resp.status_code == 200

            # 2. Formal dispute initiation creates PY-01 dispute + single CRM case
            disp_resp = client.post(f"/api/claims/{claim_id}/initiate-dispute", json={
                "provider_formally_initiates": True,
                "reason": "Provider disputes allowed amount.",
                "amount_in_dispute": "300.00",
                "received_date": "2026-11-01",
                "deadline": "2027-01-01",
                "assigned_reviewer": "crm-reviewer",
            })
            assert disp_resp.status_code == 201, disp_resp.text
            dispute_id = disp_resp.json()["dispute"]["id"]

            # 3. Run Pre-IDR workflow PY-01 -> PY-14 and verify single CRM case updated
            eob_bytes = (
                "EXPLANATION OF BENEFITS (EOB)\n"
                f"Claim Number: {claim_num}\n"
                "Member ID: MEM-CRM-1\n"
                "Provider NPI: 1234567893\n"
                "Date of Service: 2026-10-15\n"
                "Billed Amount: 1500.00\n"
                "Allowed Amount: 1200.00\n"
                "Paid Amount: 1200.00\n"
                "Diagnosis Code: J18.9\n"
                "CPT Code: 99213\n"
            ).encode("utf-8")
            wf_resp = client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": json.dumps({
                        "claimId": claim_num,
                        "provider": "CRM Integration Clinic",
                        "member": "MEM-CRM-1",
                        "serviceDate": "2026-10-15",
                        "receivedDate": "2026-11-01",
                        "deadline": "2027-01-01",
                        "assignedUser": "crm-reviewer",
                        "amount": "300.00",
                        "billedAmount": "1500.00",
                        "allowedAmount": "1200.00",
                        "paidAmount": "1200.00",
                        "adjustments": "300.00",
                        "memberResponsibility": "0.00",
                        "reason": "Provider disputes allowed amount.",
                        "claimType": "PROFESSIONAL",
                        "claimRecordId": claim_id,
                    }),
                    "qpa_input": json.dumps({
                        "supplied_qpa": "1200.00",
                        "plan_id": "PLAN-CRM-IT",
                        "procedure_codes": ["99213"],
                        "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                        "calculation_inputs": {
                            "median_contracted_rate_2019": "1000.00",
                            "cpi_u_index_factor": "1.20",
                        },
                    }),
                    "eligibility_input": json.dumps({
                        "payer": "Alpha Health Plan",
                        "plan_id": "PLAN-CRM-IT",
                        "plan_type": "ERISA_SELF_FUNDED",
                        "network_status": "OUT_OF_NETWORK",
                    }),
                    "eligibility_rules": json.dumps({
                        "ruleset_id": "PAYER-CRM-IT-RULES",
                        "ruleset_version": "2026.1",
                        "effective_date": "2026-01-01",
                        "provenance": "CONFIGURED",
                        "source_description": "Integration test Federal IDR rules",
                        "federal_idr": {
                            "rule_id": "FED-IDR-2026",
                            "rule_version": "2026.1",
                            "effective_date": "2022-01-01",
                            "authoritative_source": "Configured No Surprises Act Federal IDR Criteria",
                            "eligible_dispute_types": ["OUT_OF_NETWORK_PAYMENT", "QPA_DISPUTE"],
                            "eligible_plan_types": ["ERISA_SELF_FUNDED"],
                            "excluded_plan_types": ["MEDICARE", "MEDICAID"],
                            "min_service_date": "2022-01-01",
                        },
                    }),
                    "deadline_input": json.dumps({
                        "as_of": "2026-11-05",
                    }),
                    "deadline_rules": json.dumps({
                        "ruleset_id": "PAYER-CRM-DL-2026",
                        "ruleset_version": "2026.1",
                        "effective_date": "2026-01-01",
                        "provenance": "CONFIGURED",
                        "source_description": "Integration test Federal IDR deadline rules",
                        "timezone": "UTC",
                        "holidays": [],
                        "weekend_days": [5, 6],
                        "default_due_soon_days": 5,
                        "rules": [
                            {
                                "rule_id": "FED-OPEN-NEG-INIT",
                                "deadline_name": "Open Negotiation Initiation Deadline",
                                "stage": "OPEN_NEGOTIATION",
                                "pathways": ["FEDERAL_IDR"],
                                "trigger_event": "DISPUTE_RECEIVED",
                                "trigger_field": "received_date",
                                "calculation_method": "BUSINESS_DAYS",
                                "offset_days": 15,
                                "due_soon_threshold_days": 3,
                                "effective_date": "2026-01-01",
                                "rule_version": "2026.1",
                                "authoritative_source": "Configured Federal IDR Rule",
                            }
                        ],
                    }),
                },
                files={"file": ("matching_eob.txt", eob_bytes, "text/plain")},
                headers={"Idempotency-Key": f"crm-wf-{org_a.hex}"},
            )
            assert wf_resp.status_code == 201, wf_resp.text
            workflow_id = wf_resp.json()["workflow_id"]

            # Repeated manual handoff sync is idempotent and creates no duplicate cases
            for _ in range(2):
                sync_resp = client.post(
                    f"/api/payer-crm/cases/{dispute_id}/handoff",
                    headers={"Idempotency-Key": f"sync-{dispute_id}"},
                )
                assert sync_resp.status_code == 200, sync_resp.text

            cases_resp = client.get("/api/payer-crm/cases")
            assert cases_resp.status_code == 200
            matching = [c for c in cases_resp.json()["cases"] if c["disputeId"] == dispute_id]
            assert len(matching) == 1
            assert matching[0]["workflowId"] == workflow_id
            assert matching[0]["claimRecordId"] == claim_id
            assert matching[0]["handoffStatus"] == "ASSESSMENT_COMPLETE"

            detail = client.get(f"/api/payer-crm/cases/{dispute_id}").json()
            assert detail["handoff"]["schema_version"] == "1.0.0"
            assert detail["handoff"]["outputs"]["py03_reconciliation"] is not None
            assert detail["handoff"]["outputs"]["py05_qpa_validation"] is not None
            assert detail["handoff"]["outputs"]["py05_qpa_validation"]["status"] == "VALIDATED"
            assert detail["handoff"]["outputs"]["py05_qpa_validation"]["validated_qpa"] == "1200.00"
            assert detail["handoff"]["outputs"]["py06_payment_validation"] is not None
            assert detail["handoff"]["outputs"]["py07_eligibility_pathway"] is not None
            assert detail["handoff"]["outputs"]["py07_eligibility_pathway"]["status"] == "ELIGIBLE"
            assert detail["handoff"]["outputs"]["py07_eligibility_pathway"]["selected_pathway"] == "FEDERAL_IDR"
            assert detail["handoff"]["outputs"]["py08_deadline_compliance"] is not None
            assert detail["handoff"]["outputs"]["py08_deadline_compliance"]["status"] == "COMPLETED"
            assert len(detail["handoff"]["outputs"]["py08_deadline_compliance"]["upcoming_deadlines"]) == 1
            assert detail["handoff"]["outputs"]["py09_evidence_readiness"] is not None
            assert detail["handoff"]["outputs"]["py10_communication_quality"] is not None
            assert detail["handoff"]["outputs"]["py11_batching"] is not None
            assert detail["handoff"]["outputs"]["py12_financial_exposure"] is not None
            assert detail["handoff"]["outputs"]["py13_dispute_triage"] is not None
            assert detail["handoff"]["outputs"]["py14_similar_disputes"] is not None
            assert detail["handoff"]["outputs"]["py15_negotiation_strategy"] is not None
            assert detail["handoff"]["outputs"]["py16_idr_readiness"] is not None
            catalog = {item["agent_id"]: item for item in detail["agentCatalog"]}
            for aid in ("PY-05", "PY-07", "PY-08", "PY-11", "PY-12", "PY-13", "PY-15", "PY-16"):
                assert catalog[aid]["implemented"] is True
                assert catalog[aid]["execution_status"] == "COMPLETED"
            assert detail["handoff"]["provenance"]["unimplemented_agent_ids"] == []

            # 4. Negotiation & settlement flow
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/open",
                json={"reason": "Reviewer opens negotiation after PY review."},
            ).status_code == 200

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "PAYER_OFFER", "amount": "150.00", "notes": "Initial payer offer"},
            ).status_code == 200

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "PROVIDER_COUNTEROFFER", "amount": "225.00", "notes": "Provider counteroffer"},
            ).status_code == 200

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/communications",
                json={"party": "REVIEWER", "channel": "PORTAL", "message": "Discussed allowed amount split with provider."},
            ).status_code == 200

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/offers",
                json={"action_type": "ACCEPT", "amount": "200.00", "notes": "Reviewer accepts $200 compromise."},
            ).status_code == 200

            settle_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/settlement",
                json={
                    "settlement_amount": "200.00",
                    "settlement_terms": "Full and final settlement at $200.00.",
                    "agreed_by_both_parties": True,
                    "notes": "Both parties signed.",
                },
            )
            assert settle_resp.status_code == 200
            assert settle_resp.json()["case"]["negotiationStatus"] == "AGREEMENT_REACHED"
            assert settle_resp.json()["case"]["settlementFulfillmentStatus"] == "PENDING"

            # Cannot close before fulfillment
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/close",
                json={"closure_notes": "Premature closure"},
            ).status_code == 409

            fulfill_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/settlement/fulfill",
                json={"fulfillment_reference": "SIM-PAY-200", "notes": "Settlement payout verified."},
            )
            assert fulfill_resp.status_code == 200
            assert fulfill_resp.json()["case"]["settlementFulfillmentStatus"] == "FULFILLED"

            close_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/close",
                json={"closure_notes": "Settlement fulfilled and closed."},
            )
            assert close_resp.status_code == 200
            assert close_resp.json()["case"]["negotiationStatus"] == "CLOSED"
            assert close_resp.json()["dispute"]["status"] == "Resolved"

            # 5. Cross-tenant isolation check
            current_actor = AuthenticatedActor(
                issuer="https://crm-it.invalid",
                subject="admin-b",
                organization_id=org_b,
                role=Role.PAYER_ADMINISTRATOR,
            )
            assert client.get(f"/api/payer-crm/cases/{dispute_id}").status_code == 404
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original
        _cleanup_org(org_a)
        _cleanup_org(org_b)


def test_failed_negotiation_human_idr_lifecycle_postgres():
    org_id = _create_org("CRM_IDR_IT")
    actor = AuthenticatedActor(
        issuer="https://crm-it.invalid",
        subject=f"reviewer-{uuid4().hex[:8]}",
        organization_id=org_id,
        role=Role.PAYER_ADMINISTRATOR,
    )
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: actor

    try:
        with TestClient(app) as client:
            intake_payload = {
                "claimId": f"CLM-IDR-{org_id.hex[:8]}",
                "provider": "IDR Test Hospital",
                "member": "MEM-IDR-1",
                "serviceDate": "2026-10-15",
                "receivedDate": "2026-11-01",
                "deadline": "2027-01-15",
                "assignedUser": "idr-reviewer",
                "amount": "500.00",
                "billedAmount": "2000.00",
                "allowedAmount": "1500.00",
                "paidAmount": "1500.00",
                "reason": "IDR escalation test",
            }
            idemp_key = f"intake-idr-{org_id.hex}"
            r1 = client.post("/api/payer-preidr/disputes/intake", json=intake_payload, headers={"Idempotency-Key": idemp_key})
            r2 = client.post("/api/payer-preidr/disputes/intake", json=intake_payload, headers={"Idempotency-Key": idemp_key})
            assert r1.status_code == 201
            assert r2.status_code == 201
            dispute_id = r1.json()["data"]["dispute"]["id"]
            assert r2.json()["data"]["dispute"]["id"] == dispute_id

            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/open",
                json={"reason": "Open negotiation for IDR escalation test."},
            ).status_code == 200

            fail_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/fail",
                json={"reason": "Parties unable to reach agreement."},
            )
            assert fail_resp.status_code == 200
            fail_body = fail_resp.json()
            assert fail_body["case"]["negotiationStatus"] == "FAILED"
            assert fail_body["case"]["idrStatus"] == "READINESS_PENDING"
            assert fail_body["idrReadinessAssessment"]["implemented"] is True
            assert fail_body["idrReadinessAssessment"]["status"] == "PENDING"

            # Human authorization required before submission
            blocked_submit = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/submit",
                json={"confirm_human_submission": True, "idr_reference": "IDR-REF-1", "submission_notes": "Too early"},
            )
            assert blocked_submit.status_code == 409

            auth_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/authorize",
                json={"human_authorized": True, "authorization_reason": "Reviewer authorizes IDR."},
            )
            assert auth_resp.status_code == 200
            assert auth_resp.json()["case"]["idrStatus"] == "AUTHORIZED"

            submit_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/submit",
                json={"confirm_human_submission": True, "idr_reference": "IDR-REF-1", "submission_notes": "Filed with arbiter."},
            )
            assert submit_resp.status_code == 200
            assert submit_resp.json()["case"]["idrStatus"] == "SUBMITTED"
            assert submit_resp.json()["dispute"]["status"] == "Awaiting Determination"

            outcome_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/outcome",
                json={"outcome": "SPLIT", "determination_amount": "250.00", "determination_notes": "Arbiter split award."},
            )
            assert outcome_resp.status_code == 200
            assert outcome_resp.json()["case"]["idrStatus"] == "DETERMINATION_RECORDED"

            close_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/close",
                json={"closure_notes": "IDR outcome recorded and closed."},
            )
            assert close_resp.status_code == 200
            assert close_resp.json()["case"]["idrStatus"] == "CLOSED"
            assert close_resp.json()["dispute"]["status"] == "Resolved"
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original
        _cleanup_org(org_id)
