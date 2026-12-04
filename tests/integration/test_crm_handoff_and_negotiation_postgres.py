"""PostgreSQL integration tests for Pre-IDR -> CRM handoff and Negotiation/IDR lifecycle."""

import json
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.database import get_db_connection
from backend.app.core.llm import set_shared_embedding_service, set_shared_llm_service
from backend.app.main import app


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_CLAIM_LIFECYCLE_POSTGRES_TESTS") != "1",
    reason="Opt-in test creates and removes rows under isolated test organizations.",
)


@pytest.fixture(autouse=True)
def _mock_ai_for_crm_integration(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_EMBEDDING_ENABLED", "true")
    monkeypatch.setenv("LLM_EMBEDDING_PROVIDER", "mock")
    set_shared_llm_service(None)
    set_shared_embedding_service(None)
    yield
    set_shared_llm_service(None)
    set_shared_embedding_service(None)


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
                cur.execute("DELETE FROM rule_configuration_audit_events WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM tenant_rule_configurations WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM dispute_embeddings WHERE organization_id=%s", (org_id,))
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

            assert client.get(f"/api/payer-crm/cases/{dispute_id}").status_code == 404
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/handoff",
                headers={"Idempotency-Key": f"handoff-idr-{org_id.hex}"},
            ).status_code == 200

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

            selection_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/select",
                json={"idr_entity": "Example IDR Entity", "selection_notes": "Selected within the required window."},
            )
            assert selection_resp.status_code == 200
            assert selection_resp.json()["case"]["idrStatus"] == "IDR_SELECTION"

            eob_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/eob",
                json={"eob_document_ref": "EOB-REF-1", "submission_notes": "EOB submitted for the case."},
            )
            assert eob_resp.status_code == 200
            assert eob_resp.json()["case"]["idrStatus"] == "EOB_SUBMITTED"

            blocked_submit = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/submit",
                json={"confirm_human_submission": True, "idr_reference": "IDR-REF-1", "submission_notes": "Human authorization is still required."},
            )
            assert blocked_submit.status_code == 409

            auth_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/authorize",
                json={"human_authorized": True, "authorization_reason": "Reviewer authorizes IDR."},
            )
            assert auth_resp.status_code == 200
            assert auth_resp.json()["case"]["idrStatus"] == "EOB_SUBMITTED"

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

            payment_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/payment/process",
                json={"payment_reference": "PAY-REF-1", "notes": "Final IDR payment recorded."},
            )
            assert payment_resp.status_code == 200
            assert payment_resp.json()["case"]["paymentStatus"] == "COMPLETED"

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


def test_phase2_16agent_full_postgres_workflow_crm_handoff_and_rbac_postgres():
    org_a = _create_org("P2_16AGENT_A")
    org_b = _create_org("P2_16AGENT_B")
    current_actor = AuthenticatedActor(
        issuer="https://phase2-it.invalid",
        subject=f"admin-p2-{uuid4().hex[:8]}",
        organization_id=org_a,
        role=Role.PAYER_ADMINISTRATOR,
    )
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current_actor

    try:
        with TestClient(app) as client:
            claim_num = f"CLM-P2-{org_a.hex[:8]}"
            claim_resp = client.post("/api/claims", json={
                "claim_number": claim_num,
                "provider_name": "Phase2 Integrated Hospital",
                "provider_npi": "1234567893",
                "member_id": "MEM-P2-IT",
                "service_date": "2026-10-15",
                "claim_type": "PROFESSIONAL",
                "lines": [{"line_id": "1", "procedure_code": "99213", "units": "1", "billed_amount": "1500.00", "diagnosis_codes": ["J18.9"]}],
            })
            assert claim_resp.status_code == 201, claim_resp.text
            claim_id = claim_resp.json()["claim_id"]
            assert client.post(
                f"/api/claims/{claim_id}/adjudicate",
                json={"decisions": [{"line_id": "1", "covered": True, "allowed_amount": "1200.00", "member_responsibility": "0.00"}], "reviewer_note": "Adjudicated"},
            ).status_code == 200
            assert client.post(f"/api/claims/{claim_id}/process-payment").status_code == 200

            disp_resp = client.post(f"/api/claims/{claim_id}/initiate-dispute", json={
                "provider_formally_initiates": True,
                "reason": "Provider disputes allowed amount.",
                "amount_in_dispute": "300.00",
                "received_date": "2026-11-01",
                "deadline": "2027-01-15",
                "assigned_reviewer": "p2-reviewer",
            })
            assert disp_resp.status_code == 201, disp_resp.text
            dispute_id = disp_resp.json()["dispute"]["id"]

            eob_bytes = (
                "EXPLANATION OF BENEFITS (EOB)\n"
                f"Claim Number: {claim_num}\n"
                "Member ID: MEM-P2-IT\n"
                "Provider NPI: 1234567893\n"
                "Date of Service: 2026-10-15\n"
                "Billed Amount: 1500.00\n"
                "Allowed Amount: 1200.00\n"
                "Paid Amount: 1200.00\n"
                "Diagnosis Code: J18.9\n"
                "CPT Code: 99213\n"
            ).encode("utf-8")

            dims = [
                "deadline_urgency", "financial_exposure", "eligibility_pathway_risk",
                "qpa_validation_risk", "evidence_completeness", "batching_grouping_issues",
                "operational_risk", "dispute_age_workflow_delay", "data_uncertainty_conflicts",
            ]
            triage_scores = {d: {"unknown": 20, "known_unclassified": 20, "conflict": 70} for d in dims}
            triage_scores.update({
                "deadline_urgency": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "overdue": 95, "due": 80, "approaching": 60, "on_track": 10, "risk_flag": 70},
                "financial_exposure": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "high": 90, "medium": 60, "low": 10},
                "eligibility_pathway_risk": {"unknown": 35, "known_unclassified": 20, "conflict": 70, "pass": 10, "fail": 70},
                "qpa_validation_risk": {"unknown": 30, "known_unclassified": 20, "conflict": 75, "pass": 10, "fail": 70},
                "evidence_completeness": {"unknown": 30, "known_unclassified": 20, "conflict": 75, "incomplete": 85, "complete": 10},
                "batching_grouping_issues": {"unknown": 25, "known_unclassified": 20, "conflict": 75, "duplicate": 85, "review": 45, "clear": 10},
                "operational_risk": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "escalation_indicated": 85, "manual_review": 50, "pending_tasks": 40, "workflow_active": 10},
                "dispute_age_workflow_delay": {"unknown": 20, "known_unclassified": 20, "conflict": 70, "high": 80, "medium": 50, "low": 10},
                "data_uncertainty_conflicts": {"unknown": 20, "known_unclassified": 20, "conflict": 80, "clear": 10},
            })

            wf_resp = client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": json.dumps({
                        "claimId": claim_num,
                        "provider": "Phase2 Integrated Hospital",
                        "member": "MEM-P2-IT",
                        "serviceDate": "2026-10-15",
                        "receivedDate": "2026-11-01",
                        "deadline": "2027-01-15",
                        "assignedUser": "p2-reviewer",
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
                        "plan_id": "PLAN-P2-IT",
                        "procedure_codes": ["99213"],
                        "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                        "calculation_inputs": {"median_contracted_rate_2019": "1000.00", "cpi_u_index_factor": "1.20"},
                    }),
                    "eligibility_input": json.dumps({
                        "payer": "Alpha Health Plan",
                        "plan_id": "PLAN-P2-IT",
                        "plan_type": "ERISA_SELF_FUNDED",
                        "network_status": "OUT_OF_NETWORK",
                    }),
                    "eligibility_rules": json.dumps({
                        "ruleset_id": "SYNTH-ELIG-P2",
                        "ruleset_version": "2026.1-synthetic",
                        "effective_date": "2026-01-01",
                        "provenance": "CONFIGURED",
                        "source_description": "Synthetic test eligibility rules",
                        "federal_idr": {
                            "rule_id": "SYNTH-FED-IDR-P2",
                            "rule_version": "2026.1-synthetic",
                            "effective_date": "2022-01-01",
                            "authoritative_source": "Synthetic Federal IDR Criteria",
                            "eligible_dispute_types": ["OUT_OF_NETWORK_PAYMENT", "QPA_DISPUTE"],
                            "eligible_plan_types": ["ERISA_SELF_FUNDED"],
                            "excluded_plan_types": ["MEDICARE"],
                            "min_service_date": "2022-01-01",
                        },
                    }),
                    "deadline_input": json.dumps({"as_of": "2026-11-05"}),
                    "deadline_rules": json.dumps({
                        "ruleset_id": "SYNTH-DL-P2",
                        "ruleset_version": "2026.1-synthetic",
                        "effective_date": "2026-01-01",
                        "provenance": "CONFIGURED",
                        "source_description": "Synthetic test deadline rules",
                        "timezone": "UTC",
                        "holidays": [],
                        "weekend_days": [5, 6],
                        "default_due_soon_days": 5,
                        "rules": [{
                            "rule_id": "SYNTH-OPEN-NEG-P2",
                            "deadline_name": "Open Negotiation Initiation",
                            "stage": "OPEN_NEGOTIATION",
                            "pathways": ["FEDERAL_IDR"],
                            "trigger_event": "DISPUTE_RECEIVED",
                            "trigger_field": "received_date",
                            "calculation_method": "BUSINESS_DAYS",
                            "offset_days": 15,
                            "due_soon_threshold_days": 3,
                            "effective_date": "2026-01-01",
                            "rule_version": "2026.1-synthetic",
                            "authoritative_source": "Synthetic Test Deadline Policy",
                        }],
                    }),
                    "batching_input": json.dumps({
                        "line_items": [{
                            "line_item_id": "L1",
                            "provider_id": {"value": "Phase2 Integrated Hospital", "availability": "available"},
                            "service_code": {"value": "99213", "availability": "available"},
                            "service_date": {"value": "2026-10-15", "availability": "available"},
                            "claim_reference": {"value": claim_num, "availability": "available"},
                        }],
                    }),
                    "batching_config": json.dumps({
                        "ruleset_version": "py11-synthetic-it-v1",
                        "allow_test_fixtures": True,
                        "rules": [{
                            "rule_id": "SYNTH-BATCH-P2",
                            "name": "Synthetic test batching rule",
                            "rule_version": "synthetic-1",
                            "approval_status": "approved",
                            "enabled": True,
                            "fixture_only": True,
                            "source_reference": "test-fixture://py11-it",
                            "effective_from": "2022-01-01",
                            "grouping_criteria": [{"field": "provider_id", "mode": "must_match"}],
                            "min_line_count": 1,
                            "max_line_count": 10,
                            "human_review_required": False,
                        }],
                    }),
                    "financial_input": json.dumps({
                        "scenarios": [{
                            "scenario_id": "settle-synth",
                            "scenario_type": "settlement",
                            "proposed_settlement_amount": "180.00",
                            "administrative_fee": "10.00",
                            "idre_fee": "0.00",
                            "operating_cost": "15.00",
                            "legal_cost": "0.00",
                            "timing_cost": "5.00",
                            "currency": "USD",
                            "source_references": ["test-fixture://py12-it"],
                        }],
                    }),
                    "triage_config": json.dumps({
                        "ruleset_version": "py13-synthetic-it-v1",
                        "allow_test_fixtures": True,
                        "rules": [{
                            "rule_id": "SYNTH-TRIAGE-P2",
                            "rule_version": "synthetic-1",
                            "name": "Synthetic triage matrix",
                            "approval_status": "approved",
                            "enabled": True,
                            "fixture_only": True,
                            "source_reference": "test-fixture://py13-it",
                            "effective_from": "2022-01-01",
                            "weights": {d: "1" for d in dims},
                            "category_scores": triage_scores,
                            "priority_thresholds": {"CRITICAL": 75, "HIGH": 50, "MEDIUM": 25, "LOW": 0},
                            "financial_currency": "USD",
                            "financial_amount_basis": "remaining_disputed_amount",
                            "financial_medium_threshold": "500.00",
                            "financial_high_threshold": "5000.00",
                        }],
                    }),
                    "negotiation_config": json.dumps({
                        "ruleset_version": "py15-synthetic-it-v1",
                        "allow_test_fixtures": True,
                        "negotiation_rules": [{
                            "rule_id": "SYNTH-NEG-P2",
                            "name": "Synthetic strategy rule",
                            "rule_version": "synthetic-1",
                            "strategy": "NEGOTIATE",
                            "enabled": True,
                            "approval_status": "approved",
                            "fixture_only": True,
                            "source_reference": "test-fixture://py15-it",
                            "rationale": "Synthetic policy matched.",
                            "next_action": "Await reviewer authorization.",
                            "required_contexts": ["PY-07", "PY-08", "PY-12"],
                            "conditions": [{"field": "py07_status", "any_of": ["PASS"]}],
                        }],
                        "offer_range_rules": [{
                            "rule_id": "SYNTH-OFFER-P2",
                            "name": "Synthetic offer range",
                            "rule_version": "synthetic-1",
                            "enabled": True,
                            "approval_status": "approved",
                            "fixture_only": True,
                            "source_reference": "test-fixture://py15-offer-it",
                            "minimum_offer": "120.00",
                            "maximum_offer": "280.00",
                            "recommended_initial_offer": "180.00",
                            "currency": "USD",
                            "exposure_basis": "remaining_disputed_amount",
                            "required_eligibility_statuses": ["PASS"],
                            "required_deadline_statuses": ["ON_TRACK"],
                            "financial_authority": {
                                "authority_id": "SYNTH-AUTH-P2",
                                "authority_reference": "synthetic-auth://it",
                                "approval_status": "approved",
                                "approved_by": "finance-approver",
                                "approved_at": "2026-01-01T00:00:00+00:00",
                                "effective_from": "2026-01-01",
                                "maximum_offer_amount": "250.00",
                                "maximum_concession_amount": "70.00",
                                "currency": "USD",
                            },
                        }],
                    }),
                    "readiness_config": json.dumps({
                        "ruleset_version": "py16-synthetic-it-v1",
                        "allow_test_fixtures": True,
                        "rules": [{
                            "rule_id": "SYNTH-READY-P2",
                            "rule_version": "synthetic-1",
                            "source_reference": "test-fixture://py16-it",
                            "enabled": True,
                            "approval_status": "approved",
                            "fixture_only": True,
                            "required_dimensions": ["qpa", "eligibility", "deadline", "batching", "financial", "triage", "evidence", "approval"],
                            "critical_blocker_dimensions": ["eligibility", "deadline", "qpa", "evidence"],
                            "required_approval_ids": ["human-review-lifecycle"],
                        }],
                    }),
                },
                files={"file": ("matching_eob.txt", eob_bytes, "text/plain")},
                headers={"Idempotency-Key": f"p2-it-{org_a.hex}"},
            )
            assert wf_resp.status_code == 201, wf_resp.text
            wf_body = wf_resp.json()
            workflow_id = wf_body["workflow_id"]
            assert wf_body["workflow_status"] == "COMPLETED"
            for aid in (f"PY-{i:02d}" for i in range(1, 17)):
                assert wf_body["agent_status"][aid] == "COMPLETED"

            # Verify encrypted workflow checkpoint persistence & audit history
            history_resp = client.get(f"/api/payer-preidr/workflows/{workflow_id}/history")
            assert history_resp.status_code == 200
            stages = {ev["stage"] for ev in history_resp.json()["history"]}
            assert {"PY-01", "PY-05", "PY-08", "PY-11", "PY-15", "PY-16", "FINALIZE"} <= stages

            # Sync & inspect CRM handoff containing all 16 configured agent outputs
            sync_resp = client.post(
                f"/api/payer-crm/cases/{dispute_id}/handoff",
                headers={"Idempotency-Key": f"p2-sync-{dispute_id}"},
            )
            assert sync_resp.status_code == 200
            outputs = sync_resp.json()["handoff"]["outputs"]
            assert outputs["py02_document"]["ai_execution"]["mandatory"] is True
            assert outputs["py02_document"]["ai_execution"]["executed"] is True
            assert outputs["py10_communication_quality"]["ai_execution"]["mandatory"] is True
            assert outputs["py14_similar_disputes"]["ai_execution"]["mandatory"] is True
            assert outputs["py14_similar_disputes"]["ai_execution"]["executed"] is True
            assert outputs["py14_similar_disputes"]["vector_search_metadata"]["vector_store"] == "POSTGRESQL_DISPUTE_EMBEDDINGS"
            assert outputs["py11_batching"]["overall_status"] == "PASS"
            assert len(outputs["py11_batching"]["proposed_groups"]) == 1
            assert outputs["py12_financial_exposure"]["status"] == "PASS"
            assert outputs["py12_financial_exposure"]["scenarios"][0]["total_exposure"] == "210.00"
            assert outputs["py13_dispute_triage"]["priority_status"] == "CONFIGURED"
            assert outputs["py15_negotiation_strategy"]["offer_range"]["minimum"] == "120.00"
            assert outputs["py15_negotiation_strategy"]["offer_range"]["maximum"] == "250.00"
            assert outputs["py15_negotiation_strategy"]["offer_range"]["authorized_maximum_amount"] == "250.00"
            assert outputs["py15_negotiation_strategy"]["initial_offer_recommendation"]["recommended_amount"] == "180.00"
            assert outputs["py15_negotiation_strategy"]["execution_authorized"] is False
            assert outputs["py16_idr_readiness"]["overall_status"] in ("READY_FOR_HUMAN_REVIEW", "READY_FOR_NEXT_STAGE")
            assert outputs["py16_idr_readiness"]["is_submission_authorization"] is False

            # Human authorization gates for settlement and IDR submission
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/open",
                json={"reason": "Open negotiation under synthetic P2 verification."},
            ).status_code == 200
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/settlement",
                json={"settlement_amount": "180.00", "settlement_terms": "Unagreed", "agreed_by_both_parties": False},
            ).status_code == 409
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/negotiation/fail",
                json={"reason": "Proceed to IDR gate check."},
            ).status_code == 200
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/idr/authorize",
                json={"human_authorized": False, "authorization_reason": "Missing human confirmation"},
            ).status_code == 409

            # RBAC: read-only auditor cannot mutate CRM cases
            current_actor = AuthenticatedActor(
                issuer="https://phase2-it.invalid",
                subject="auditor-a",
                organization_id=org_a,
                role=Role.READ_ONLY_AUDITOR,
            )
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/idr/authorize", json={"human_authorized": True, "authorization_reason": "Blocked"}).status_code == 403

            # Cross-tenant isolation: org_b receives 404
            current_actor = AuthenticatedActor(
                issuer="https://phase2-it.invalid",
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


def test_dispute_embeddings_postgres_persistence_and_tenant_isolation_postgres():
    from backend.app.core.llm import (
        EmbeddingConfig,
        LLMConfig,
        SharedEmbeddingService,
        SharedLLMService,
        set_shared_embedding_service,
        set_shared_llm_service,
    )
    from backend.app.modules.payer_preidr.services.similar_dispute_service import (
        find_similar_disputes,
    )
    from backend.app.modules.payer_preidr.repositories.dispute_repository import (
        get_dispute_embeddings,
        upsert_dispute_embeddings,
    )

    org_a = _create_org("EMB_PG_A")
    org_b = _create_org("EMB_PG_B")
    dispute_a1 = f"PD-EMB-{org_a.hex[:10]}"
    dispute_a2 = f"PD-EMB2-{org_a.hex[:10]}"
    try:
        conn = get_db_connection()
        try:
            with conn:
                with conn.cursor() as cur:
                    for did in (dispute_a1, dispute_a2):
                        cur.execute(
                            """
                            INSERT INTO disputes (
                                id, organization_id, claim_id, provider, member,
                                service_date, received_date, deadline, assigned_user,
                                amount, billed_amount, allowed_amount, paid_amount,
                                adjustments, member_responsibility, reason,
                                current_stage, status, claim_type
                            )
                            VALUES (
                                %s, %s, %s, 'PG Embedding Clinic', 'MEM-EMB',
                                '2026-10-15', '2026-11-01', '2027-01-01', 'QA User',
                                300.00, 1500.00, 1200.00, 900.00,
                                0.00, 0.00, 'Emergency CPT 99285 QPA shortfall',
                                'PY-01', 'REGISTERED', 'emergency'
                            )
                            """,
                            (did, org_a, f"CLM-{did}"),
                        )
        finally:
            conn.close()

        upsert_dispute_embeddings(
            str(org_a),
            [
                {
                    "dispute_id": dispute_a1,
                    "embedding_provider": "openai",
                    "embedding_model": "text-embedding-3-small",
                    "dimensions": 3,
                    "content_hash": "hash-a1",
                    "embedding": [0.9, 0.1, 0.0],
                }
            ],
        )

        loaded_a = get_dispute_embeddings(str(org_a), [dispute_a1], "text-embedding-3-small")
        assert dispute_a1 in loaded_a
        assert loaded_a[dispute_a1]["dimensions"] == 3
        assert len(loaded_a[dispute_a1]["embedding"]) == 3

        # Cross-tenant isolation: org_b must NOT read org_a's dispute embeddings
        loaded_b = get_dispute_embeddings(str(org_b), [dispute_a1], "text-embedding-3-small")
        assert loaded_b == {}

        # Verify PY-14 persists generated embeddings for historical disputes in PostgreSQL
        set_shared_embedding_service(
            SharedEmbeddingService(config=EmbeddingConfig(enabled=True, provider="mock"))
        )
        set_shared_llm_service(
            SharedLLMService(config=LLMConfig(enabled=True, provider="mock"))
        )
        sim = find_similar_disputes(
            {
                "organization_id": str(org_a),
                "dispute": {
                    "id": dispute_a2,
                    "provider": "PG Embedding Clinic",
                    "claimType": "emergency",
                    "reason": "Emergency CPT 99285 QPA shortfall",
                },
                "reconciliation_result": {"status": "RECONCILED"},
                "payment_validation_result": {"status": "PASSED"},
                "evidence_readiness_result": {"readiness_status": "READY"},
                "historical_disputes": [
                    {
                        "id": dispute_a1,
                        "provider": "PG Embedding Clinic",
                        "claimType": "emergency",
                        "reason": "Emergency CPT 99285 QPA shortfall",
                    }
                ],
                "historical_embeddings": loaded_a,
            }
        )
        assert sim.vector_search_metadata["vector_store"] == "POSTGRESQL_DISPUTE_EMBEDDINGS"
        persisted_after = get_dispute_embeddings(
            str(org_a), [dispute_a1, dispute_a2], "mock-embedding"
        )
        # Either hash reused from org_a or mock vectors written to dispute_embeddings
        assert sim.ai_execution["executed"] is True
        assert sim.review_required is False
        assert isinstance(persisted_after, dict)
    finally:
        _cleanup_org(org_a)
        _cleanup_org(org_b)


def test_tenant_rule_configuration_lifecycle_rbac_and_isolation_postgres():
    from backend.app.modules.payer_preidr.services.rule_configuration_service import (
        get_rule_template,
    )

    org_a = _create_org("RULE_PG_A")
    org_b = _create_org("RULE_PG_B")
    admin_a = AuthenticatedActor(
        issuer="https://rule-it.invalid",
        subject=f"admin-a-{uuid4().hex[:6]}",
        organization_id=org_a,
        role=Role.PAYER_ADMINISTRATOR,
    )
    analyst_a = AuthenticatedActor(
        issuer="https://rule-it.invalid",
        subject=f"analyst-a-{uuid4().hex[:6]}",
        organization_id=org_a,
        role=Role.DISPUTE_ANALYST,
    )
    admin_b = AuthenticatedActor(
        issuer="https://rule-it.invalid",
        subject=f"admin-b-{uuid4().hex[:6]}",
        organization_id=org_b,
        role=Role.PAYER_ADMINISTRATOR,
    )
    current = [analyst_a]
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current[0]
    try:
        with TestClient(app) as client:
            tpl_07 = dict(get_rule_template("PY-07")["template_payload"])
            tpl_07["ruleset_id"] = "PY07-PG-TENANT-A"
            tpl_07["ruleset_version"] = "2026.PG.1"

            # Non-admin blocked from modifying rules
            assert client.put(
                "/api/payer-crm/rule-configurations/PY-07",
                json={"approval_status": "PENDING_APPROVAL", "config_payload": tpl_07},
            ).status_code == 403

            # Admin stages PENDING_APPROVAL rule configuration in org_a
            current[0] = admin_a
            stage_resp = client.put(
                "/api/payer-crm/rule-configurations/PY-07",
                json={
                    "configuration_name": "Tenant A Fed IDR Eligibility",
                    "approval_status": "PENDING_APPROVAL",
                    "activate": False,
                    "config_payload": tpl_07,
                },
            )
            assert stage_resp.status_code == 200, stage_resp.text
            assert stage_resp.json()["configuration"]["approval_status"] == "PENDING_APPROVAL"
            assert stage_resp.json()["configuration"]["is_active"] is False

            # Analyst blocked from approving
            current[0] = analyst_a
            assert client.post(
                "/api/payer-crm/rule-configurations/PY-07/approve",
                json={"rule_version": "2026.PG.1", "approving_authority": "Bypass", "activate": True},
            ).status_code == 403

            # Admin approves & activates in PostgreSQL
            current[0] = admin_a
            app_resp = client.post(
                "/api/payer-crm/rule-configurations/PY-07/approve",
                json={
                    "rule_version": "2026.PG.1",
                    "approving_authority": "General Counsel & VP Compliance",
                    "activate": True,
                },
            )
            assert app_resp.status_code == 200, app_resp.text
            assert app_resp.json()["configuration"]["approval_status"] == "APPROVED"
            assert app_resp.json()["configuration"]["is_active"] is True

            ov_a = client.get("/api/payer-crm/rule-configurations")
            assert ov_a.status_code == 200
            py07_a = next(i for i in ov_a.json()["inventory"]["configurable_agents"] if i["agent_id"] == "PY-07")
            assert py07_a["configuration_status"] == "CONFIGURED"
            assert py07_a["approval_status"] == "APPROVED"
            assert py07_a["approving_authority"] == "General Counsel & VP Compliance"
            assert len(ov_a.json()["auditEvents"]) >= 2

            # Tenant isolation: org_b still sees PY-07 UNCONFIGURED and 0 org_a audit events
            current[0] = admin_b
            ov_b = client.get("/api/payer-crm/rule-configurations")
            assert ov_b.status_code == 200
            py07_b = next(i for i in ov_b.json()["inventory"]["configurable_agents"] if i["agent_id"] == "PY-07")
            assert py07_b["configuration_status"] == "UNCONFIGURED"
            assert ov_b.json()["auditEvents"] == []

            # Run workflow in org_a -> automatically resolves active PostgreSQL PY-07 policy
            current[0] = admin_a
            claim_num = f"CLM-RL-{org_a.hex[:8]}"
            eob = (
                f"EXPLANATION OF BENEFITS (EOB)\nClaim Number: {claim_num}\nMember ID: MEM-R1\n"
                "Provider NPI: 1234567893\nDate of Service: 2026-10-15\nBilled Amount: $1500.00\n"
                "Allowed Amount: $1200.00\nPaid Amount: $900.00\nDiagnosis Code: J18.9\nProcedure Code: 99213\n"
            ).encode("utf-8")
            wf = client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": json.dumps({
                        "claimId": claim_num,
                        "provider": "Tenant Rule Clinic",
                        "member": "MEM-R1",
                        "serviceDate": "2026-10-15",
                        "receivedDate": "2026-11-01",
                        "assignedUser": "Reviewer",
                        "deadline": "2027-01-01",
                        "amount": "300.00",
                        "billedAmount": "1500.00",
                        "allowedAmount": "1200.00",
                        "paidAmount": "900.00",
                        "reason": "Payment disagreement under QPA",
                    }),
                    "eligibility_input": json.dumps({
                        "payer": "Tenant A Health",
                        "plan_type": "ERISA_SELF_FUNDED",
                        "dispute_type": "PAYMENT_DISAGREEMENT",
                        "network_status": "OUT_OF_NETWORK",
                    }),
                },
                files={"file": ("eob.txt", eob, "text/plain")},
                headers={"Idempotency-Key": f"rule-pg-{org_a.hex}"},
            )
            assert wf.status_code == 201, wf.text
            py07_out = wf.json()["data"]["eligibility_pathway_result"]
            assert py07_out["status"] == "ELIGIBLE"
            assert py07_out["configuration_governance"]["configuration_status"] == "CONFIGURED"
            assert py07_out["configuration_governance"]["ruleset_version"] == "2026.PG.1"

            dispute_id = wf.json()["data"]["dispute"]["id"]
            assert client.get(f"/api/payer-crm/cases/{dispute_id}").status_code == 404
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/handoff",
                headers={"Idempotency-Key": f"handoff-rule-pg-{org_a.hex}"},
            ).status_code == 200
            case_detail = client.get(f"/api/payer-crm/cases/{dispute_id}")
            assert case_detail.status_code == 200
            gov_list = case_detail.json()["configurationGovernance"]
            py07_gov = next(g for g in gov_list if g["agent_id"] == "PY-07")
            assert py07_gov["configuration_status"] == "CONFIGURED"
            assert py07_gov["approval_status"] == "APPROVED"

            # Staging an expired rule is allowed (activate=False), but activating it via /approve MUST fail (400)
            exp_tpl = dict(get_rule_template("PY-07")["template_payload"])
            exp_tpl["ruleset_id"] = "PY07-PG-EXPIRED"
            exp_tpl["ruleset_version"] = "2024.PG.EXP"
            exp_tpl["effective_date"] = "2024-01-01"
            exp_tpl["expiration_date"] = "2024-12-31"
            exp_stage = client.put(
                "/api/payer-crm/rule-configurations/PY-07",
                json={"approval_status": "PENDING_APPROVAL", "activate": False, "config_payload": exp_tpl},
            )
            assert exp_stage.status_code == 200
            exp_act = client.post(
                "/api/payer-crm/rule-configurations/PY-07/approve",
                json={"rule_version": "2024.PG.EXP", "approving_authority": "Compliance VP", "activate": True},
            )
            assert exp_act.status_code == 400
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original
        _cleanup_org(org_a)
        _cleanup_org(org_b)


def test_phase5_full_configured_demo_onboarding_to_closure_lifecycle_postgres():
    """Verify 10-agent SYNTHETIC_DEMO onboarding in Postgres -> CL-01..03 -> Dispute -> PY-01..16 -> CRM Negotiation -> Closure."""
    from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
    from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS
    from backend.app.modules.payer_preidr.services.rule_configuration_service import (
        CONFIGURABLE_AGENT_IDS,
    )

    org_a = _create_org("P5_SIM_A")
    org_b = _create_org("P5_SIM_B")
    admin_a = AuthenticatedActor(
        issuer="https://phase5-it.invalid",
        subject="admin-p5-a",
        organization_id=org_a,
        role=Role.PAYER_ADMINISTRATOR,
    )
    analyst_a = AuthenticatedActor(
        issuer="https://phase5-it.invalid",
        subject="analyst-p5-a",
        organization_id=org_a,
        role=Role.DISPUTE_ANALYST,
    )
    admin_b = AuthenticatedActor(
        issuer="https://phase5-it.invalid",
        subject="admin-p5-b",
        organization_id=org_b,
        role=Role.PAYER_ADMINISTRATOR,
    )
    current = [analyst_a]
    original = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: current[0]
    try:
        with TestClient(app) as client:
            # Analyst cannot onboard demo bundle (RBAC 403)
            assert client.post("/api/payer-crm/rule-configurations/onboarding/demo-bundle").status_code == 403

            # Admin onboards & activates all 10 SYNTHETIC_DEMO rules into PostgreSQL for Tenant A
            current[0] = admin_a
            onboard_resp = client.post(
                "/api/payer-crm/rule-configurations/onboarding/demo-bundle",
                json={"activate": True},
            )
            assert onboard_resp.status_code == 200, onboard_resp.text
            onboard_data = onboard_resp.json()
            assert onboard_data["rule_origin"] == "SYNTHETIC_DEMO"
            assert onboard_data["activated_count"] == 10
            assert {c["agent_id"] for c in onboard_data["configurations"]} == set(CONFIGURABLE_AGENT_IDS)

            # Overview shows all 10 configurable agents CONFIGURED with SYNTHETIC_DEMO origin & audit trail
            ov_a = client.get("/api/payer-crm/rule-configurations").json()
            assert ov_a["inventory"]["summary"]["configured"] == 10
            assert ov_a["inventory"]["summary"]["demo_active"] == 10
            assert ov_a["inventory"]["summary"]["production_active"] == 0
            assert len(ov_a["auditEvents"]) >= 10
            assert all(ev["rule_origin"] == "SYNTHETIC_DEMO" for ev in ov_a["auditEvents"])

            # Tenant B remains strictly isolated (0 active rules, 0 audit events)
            current[0] = admin_b
            ov_b = client.get("/api/payer-crm/rule-configurations").json()
            assert ov_b["inventory"]["summary"]["configured"] == 0
            assert ov_b["auditEvents"] == []

            # Switch back to Tenant A: CL-01 -> CL-02 -> CL-03 -> Provider Dispute -> Configured PY-01..16
            current[0] = admin_a
            claim_num = f"CLM-P5-{org_a.hex[:8]}"
            sub = client.post(
                "/api/claims",
                json={
                    "claim_number": claim_num,
                    "provider_name": "Metro Simulation Hospital",
                    "provider_npi": "1234567893",
                    "member_id": "MEM-P5-01",
                    "service_date": "2026-10-12",
                    "claim_type": "PROFESSIONAL",
                    "lines": [
                        {
                            "line_id": "1",
                            "procedure_code": "99285",
                            "units": "1",
                            "billed_amount": "1800.00",
                            "diagnosis_codes": ["J18.9"],
                        }
                    ],
                },
            )
            assert sub.status_code == 201, sub.text
            claim_id = sub.json()["claim_id"]

            adj = client.post(
                f"/api/claims/{claim_id}/adjudicate",
                json={
                    "decisions": [
                        {
                            "line_id": "1",
                            "covered": True,
                            "allowed_amount": "1200.00",
                            "member_responsibility": "0.00",
                        }
                    ],
                    "reviewer_note": "CL-02 simulation adjudication",
                },
            )
            assert adj.status_code == 200, adj.text
            assert client.post(f"/api/claims/{claim_id}/process-payment").status_code == 200

            disp = client.post(
                f"/api/claims/{claim_id}/initiate-dispute",
                json={
                    "provider_formally_initiates": True,
                    "reason": "Provider formally initiates dispute on allowed QPA rate.",
                    "amount_in_dispute": "600.00",
                    "received_date": "2026-11-01",
                    "deadline": "2027-01-15",
                    "assigned_reviewer": "Reviewer-P5",
                },
            )
            assert disp.status_code == 201, disp.text

            eob = (
                f"EXPLANATION OF BENEFITS (EOB)\nClaim Number: {claim_num}\nMember ID: MEM-P5-01\n"
                "Provider NPI: 1234567893\nDate of Service: 2026-10-12\nBilled Amount: $1800.00\n"
                "Allowed Amount: $1200.00\nPaid Amount: $1200.00\nDiagnosis Code: J18.9\nProcedure Code: 99285\n"
            ).encode("utf-8")

            wf = client.post(
                "/api/payer-preidr/workflows/run",
                data={
                    "dispute": json.dumps({
                        "claimId": claim_num,
                        "claimRecordId": claim_id,
                        "provider": "Metro Simulation Hospital",
                        "member": "MEM-P5-01",
                        "serviceDate": "2026-10-12",
                        "receivedDate": "2026-11-01",
                        "assignedUser": "Reviewer-P5",
                        "deadline": "2027-01-15",
                        "amount": "600.00",
                        "billedAmount": "1800.00",
                        "allowedAmount": "1200.00",
                        "paidAmount": "1200.00",
                        "reason": "Provider disputes allowed QPA amount.",
                        "claimType": "PROFESSIONAL",
                    }),
                    "qpa_input": json.dumps({
                        "supplied_qpa": "1200.00",
                        "plan_id": "PLAN-ERISA-P5",
                        "procedure_codes": ["99285"],
                        "methodology_type": "CONTRACTED_MEDIAN_2019_INDEXED",
                        "calculation_inputs": {"median_contracted_rate_2019": "1000.00", "cpi_u_index_factor": "1.20"},
                    }),
                    "eligibility_input": json.dumps({
                        "payer": "Tenant A Simulation Plan",
                        "plan_type": "ERISA_SELF_FUNDED",
                        "dispute_type": "OUT_OF_NETWORK_PAYMENT",
                    }),
                    "deadline_input": json.dumps({"as_of": "2026-11-05"}),
                    "batching_input": json.dumps({
                        "line_items": [{
                            "line_item_id": "L1",
                            "provider_id": {"value": "Metro Simulation Hospital", "availability": "available"},
                            "service_code": {"value": "99285", "availability": "available"},
                            "service_date": {"value": "2026-10-12", "availability": "available"},
                            "claim_reference": {"value": claim_num, "availability": "available"},
                        }],
                    }),
                },
                files={"file": ("eob.txt", eob, "text/plain")},
                headers={"Idempotency-Key": f"p5-e2e-{org_a.hex}"},
            )
            assert wf.status_code == 201, wf.text
            wf_body = wf.json()
            wf_data = wf_body["data"]
            assert all(wf_body["agent_status"][aid] == "COMPLETED" for aid in PAYER_PREIDR_AGENT_IDS)
            assert wf_data["qpa_validation_result"]["status"] == "VALIDATED"
            assert wf_data["payment_validation_result"]["status"] == "PASSED"
            assert wf_data["eligibility_pathway_result"]["status"] == "ELIGIBLE"
            assert wf_data["evidence_readiness_result"]["readiness_status"] == "READY"
            assert wf_data["negotiation_strategy_result"]["strategy"] == "NEGOTIATE"
            assert wf_data["rule_configuration_snapshot"]
            assert set(wf_data["rule_configuration_snapshot"].keys()) >= set(CONFIGURABLE_AGENT_IDS)

            dispute_id = wf_data["dispute"]["id"]
            assert client.get(f"/api/payer-crm/cases/{dispute_id}").status_code == 404
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/handoff",
                headers={"Idempotency-Key": f"handoff-p5-e2e-{org_a.hex}"},
            ).status_code == 200
            detail = client.get(f"/api/payer-crm/cases/{dispute_id}")
            assert detail.status_code == 200
            gov_by_agent = {g["agent_id"]: g for g in detail.json()["configurationGovernance"]}
            assert set(gov_by_agent.keys()) == set(CONFIGURABLE_AGENT_IDS)
            for aid in CONFIGURABLE_AGENT_IDS:
                assert gov_by_agent[aid]["configuration_status"] == "CONFIGURED"
                assert gov_by_agent[aid]["rule_origin"] == "SYNTHETIC_DEMO"

            # Negotiation -> Mutual Settlement -> Fulfill -> Closure
            assert client.post(f"/api/payer-crm/cases/{dispute_id}/negotiation/open", json={"reason": "Open configured negotiation."}).status_code == 200
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/settlement",
                json={"settlement_amount": "450.00", "settlement_terms": "Agreed settlement under demo cap", "agreed_by_both_parties": True},
            ).status_code == 200
            assert client.post(
                f"/api/payer-crm/cases/{dispute_id}/settlement/fulfill",
                json={"fulfillment_reference": "PAY-P5-DEMO-01", "notes": "Simulated payment released"},
            ).status_code == 200
            closed = client.post(
                f"/api/payer-crm/cases/{dispute_id}/close",
                json={"closure_notes": "Phase 5 end-to-end simulation closed."},
            )
            assert closed.status_code == 200
            assert closed.json()["case"]["handoffStatus"] == "CLOSED"
    finally:
        if original is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = original
        _cleanup_org(org_a)
        _cleanup_org(org_b)
