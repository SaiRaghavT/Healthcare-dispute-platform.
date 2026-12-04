"""Unit tests for Pre-IDR -> CRM handoff, Negotiation Workspace RBAC, and IDR controls."""

from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.main import app
from backend.app.modules.payer_crm.repositories.crm_repository import (
    CaseNotFoundError,
    InvalidLifecycleStateError,
)
from backend.app.modules.payer_crm.services import handoff_service, negotiation_service
from backend.app.modules.payer_preidr.agent_registry import PAYER_PREIDR_AGENT_IDS


TENANT_A = UUID("00000000-0000-0000-0000-000000000001")
TENANT_B = UUID("00000000-0000-0000-0000-000000000002")


def _actor(role: Role, org_id: UUID = TENANT_A, subject: str = "crm-user") -> AuthenticatedActor:
    return AuthenticatedActor(
        issuer="https://test-identity.example",
        subject=subject,
        organization_id=org_id,
        role=role,
    )


def _sample_case_detail(
    dispute_id: str = "PD-TEST-1",
    neg_status: str = "NOT_STARTED",
    idr_status: str = "NOT_REQUIRED",
    fulfillment: str = "NOT_APPLICABLE",
):
    return {
        "case": {
            "caseId": str(uuid4()),
            "disputeId": dispute_id,
            "organizationId": str(TENANT_A),
            "payer": "Test Payer Plan",
            "provider": "Example Clinic",
            "claimId": "CLM-1",
            "claimRecordId": None,
            "workflowExecutionId": str(uuid4()),
            "workflowStatus": "COMPLETED",
            "handoffSchemaVersion": "1.0.0",
            "handoffStatus": "ASSESSMENT_COMPLETE",
            "sourceEvent": "WORKFLOW_FINALIZE",
            "negotiationStatus": neg_status,
            "idrStatus": idr_status,
            "settlementAmount": None,
            "settlementTerms": None,
            "settlementApprovedBy": None,
            "settlementApprovedAt": None,
            "settlementFulfillmentStatus": fulfillment,
            "settlementFulfillmentReference": None,
            "settlementFulfilledAt": None,
            "idrAuthorizedBy": None,
            "idrAuthorizedAt": None,
            "idrAuthorizationReason": None,
            "idrSubmittedBy": None,
            "idrSubmittedAt": None,
            "idrReference": None,
            "idrDeterminationOutcome": None,
            "idrDeterminationAmount": None,
            "idrDeterminationNotes": None,
            "idrDeterminationAt": None,
            "closedBy": None,
            "closedAt": None,
            "handoffCreatedAt": "2026-11-25T00:00:00+00:00",
            "handoffUpdatedAt": "2026-11-25T00:00:00+00:00",
        },
        "dispute": {"id": dispute_id, "claimId": "CLM-1", "provider": "Example Clinic", "auditHistory": []},
        "claim": None,
        "handoff": {"schema_version": "1.0.0", "outputs": {}},
        "agentCatalog": [],
        "reviewLifecycle": None,
        "negotiationEvents": [],
    }


def test_handoff_payload_exposes_only_registered_py_agents_and_marks_unimplemented():
    dispute = {
        "id": "PD-HANDOFF-1",
        "claimId": "CLM-100",
        "provider": "Clinic A",
        "member": "MEM-100",
        "amount": Decimal("250.00"),
        "currentStage": "Pre-IDR Review",
        "status": "Pending",
        "claim": {"claimRecordId": str(TENANT_B)},
    }
    workflow_state = {
        "dispute": dispute,
        "reconciliation_result": {"status": "RECONCILED", "review_required": False},
        "qpa_validation_result": {"agent_id": "PY-05", "status": "VALIDATED", "review_required": False},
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
            "review_required": False,
        },
        "evidence_readiness_result": {"agent_id": "PY-09", "readiness_status": "READY", "review_required": False},
        "communication_quality_result": {"agent_id": "PY-10", "communication_status": "NO_DRAFT", "human_review_required": False},
        "batching_result": {"overall_status": "PASS", "human_review_required": False},
        "financial_exposure_result": {"status": "PASS", "human_review_required": False},
        "dispute_triage_result": {"priority_status": "CONFIGURED", "escalation_required": False, "human_review_required": False},
        "similar_dispute_result": {"agent_id": "PY-14", "status": "INSUFFICIENT_DATA", "similar_disputes": []},
        "negotiation_strategy_result": {"recommendation_status": "RECOMMENDED", "escalation_required": False, "human_review_required": False},
        "idr_readiness_result": {"overall_status": "READY_FOR_NEXT_STAGE", "human_review_required": False},
    }
    handoff = handoff_service.build_handoff_payload(
        handoff_id=str(uuid4()),
        dispute=dispute,
        organization_id=str(TENANT_A),
        payer_name="Alpha Health Plan",
        source_event="WORKFLOW_FINALIZE",
        workflow_execution_id=str(uuid4()),
        workflow_state=workflow_state,
        agent_status={agent: "COMPLETED" for agent in PAYER_PREIDR_AGENT_IDS},
        workflow_status="COMPLETED",
        business_status="PASSED",
    )

    assert handoff.schema_version == "1.0.0"
    assert handoff.payer == "Alpha Health Plan"
    assert handoff.claim_record_id == str(TENANT_B)
    assert handoff.provenance.registered_agent_ids == list(PAYER_PREIDR_AGENT_IDS)
    assert handoff.provenance.unimplemented_agent_ids == []
    by_id = {entry.agent_id: entry for entry in handoff.agent_catalog}
    assert by_id["PY-03"].implemented is True
    assert by_id["PY-03"].available is True
    assert by_id["PY-05"].implemented is True
    assert by_id["PY-05"].available is True
    assert by_id["PY-07"].implemented is True
    assert by_id["PY-07"].available is True
    assert by_id["PY-08"].implemented is True
    assert by_id["PY-08"].available is True
    assert by_id["PY-11"].implemented is True
    assert by_id["PY-11"].available is True
    assert by_id["PY-15"].implemented is True
    assert by_id["PY-15"].available is True
    assert by_id["PY-16"].implemented is True
    assert by_id["PY-16"].available is True
    assert handoff.outputs.py03_reconciliation["status"] == "RECONCILED"
    assert handoff.outputs.py05_qpa_validation["status"] == "VALIDATED"
    assert handoff.outputs.py06_payment_validation["status"] == "PASSED"
    assert handoff.outputs.py07_eligibility_pathway["status"] == "ELIGIBLE"
    assert handoff.outputs.py08_deadline_compliance["status"] == "COMPLETED"
    assert handoff.outputs.py11_batching["overall_status"] == "PASS"
    assert handoff.outputs.py15_negotiation_strategy["recommendation_status"] == "RECOMMENDED"
    assert handoff.outputs.py16_idr_readiness["overall_status"] == "READY_FOR_NEXT_STAGE"


def test_auditor_is_strictly_read_only_across_negotiation_and_idr_endpoints():
    app.dependency_overrides[get_current_actor] = lambda: _actor(Role.READ_ONLY_AUDITOR)
    try:
        client = TestClient(app)
        endpoints = [
            ("post", "/api/payer-crm/cases/PD-1/handoff", None),
            ("post", "/api/payer-crm/cases/PD-1/negotiation/open", {"reason": "Attempt open"}),
            ("post", "/api/payer-crm/cases/PD-1/negotiation/offers", {"action_type": "PROVIDER_OFFER", "amount": "100.00", "notes": "Attempt offer"}),
            ("post", "/api/payer-crm/cases/PD-1/negotiation/communications", {"party": "PAYER", "channel": "PORTAL", "message": "Attempt message"}),
            ("post", "/api/payer-crm/cases/PD-1/negotiation/fail", {"reason": "Attempt fail"}),
            ("post", "/api/payer-crm/cases/PD-1/settlement", {"settlement_amount": "100.00", "settlement_terms": "Terms", "agreed_by_both_parties": True}),
            ("post", "/api/payer-crm/cases/PD-1/idr/authorize", {"human_authorized": True, "authorization_reason": "Attempt auth"}),
            ("post", "/api/payer-crm/cases/PD-1/idr/submit", {"confirm_human_submission": True, "idr_reference": "IDR-1", "submission_notes": "Attempt submit"}),
            ("post", "/api/payer-crm/cases/PD-1/idr/outcome", {"outcome": "SPLIT", "determination_amount": "50.00", "determination_notes": "Attempt outcome"}),
            ("post", "/api/payer-crm/cases/PD-1/close", {"closure_notes": "Attempt close"}),
        ]
        for method, path, body in endpoints:
            resp = getattr(client, method)(path, json=body) if body else getattr(client, method)(path)
            assert resp.status_code == 403, f"{path} returned {resp.status_code}"
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_analyst_cannot_perform_reviewer_negotiation_settlement_or_idr_actions():
    app.dependency_overrides[get_current_actor] = lambda: _actor(Role.DISPUTE_ANALYST)
    try:
        client = TestClient(app)
        reviewer_only = [
            ("/api/payer-crm/cases/PD-1/negotiation/open", {"reason": "Analyst open"}),
            ("/api/payer-crm/cases/PD-1/negotiation/offers", {"action_type": "PAYER_OFFER", "amount": "120.00", "notes": "Analyst payer offer"}),
            ("/api/payer-crm/cases/PD-1/negotiation/offers", {"action_type": "ACCEPT", "notes": "Analyst accept"}),
            ("/api/payer-crm/cases/PD-1/negotiation/fail", {"reason": "Analyst fail"}),
            ("/api/payer-crm/cases/PD-1/settlement", {"settlement_amount": "100.00", "settlement_terms": "Terms", "agreed_by_both_parties": True}),
            ("/api/payer-crm/cases/PD-1/idr/authorize", {"human_authorized": True, "authorization_reason": "Analyst auth"}),
            ("/api/payer-crm/cases/PD-1/idr/submit", {"confirm_human_submission": True, "idr_reference": "IDR-1", "submission_notes": "Analyst submit"}),
            ("/api/payer-crm/cases/PD-1/close", {"closure_notes": "Analyst close"}),
        ]
        for path, body in reviewer_only:
            resp = client.post(path, json=body)
            assert resp.status_code == 403, f"{path} should reject DISPUTE_ANALYST"
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_settlement_and_idr_require_explicit_human_confirmation_flags():
    reviewer = _actor(Role.REVIEWER, subject="human-rev")
    with pytest.raises(InvalidLifecycleStateError, match="both parties agreed"):
        negotiation_service.record_settlement(
            "PD-1",
            reviewer,
            settlement_amount=Decimal("200.00"),
            settlement_terms="Settled",
            agreed_by_both_parties=False,
        )
    with pytest.raises(InvalidLifecycleStateError, match="Explicit human authorization"):
        negotiation_service.authorize_idr(
            "PD-1",
            reviewer,
            human_authorized=False,
            authorization_reason="Not confirmed",
        )
    with pytest.raises(InvalidLifecycleStateError, match="explicitly confirmed"):
        negotiation_service.submit_idr(
            "PD-1",
            reviewer,
            confirm_human_submission=False,
            idr_reference="IDR-123",
            submission_notes="Attempt unconfirmed submission",
        )


def test_idr_submission_blocked_without_prior_human_authorization():
    reviewer = _actor(Role.REVIEWER, subject="human-rev")
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value
    unauth_state = {
        "case_id": uuid4(),
        "handoff_status": "IDR_ASSESSMENT",
        "negotiation_status": "FAILED",
        "idr_status": "READINESS_PENDING",
        "settlement_amount": None,
        "settlement_fulfillment_status": "NOT_APPLICABLE",
        "idr_authorized_by": None,
        "idr_submitted_by": None,
        "idr_determination_outcome": None,
        "closed_at": None,
        "review_lifecycle": None,
    }
    with (
        patch.object(negotiation_service, "get_db_connection", return_value=mock_conn),
        patch.object(negotiation_service, "_ensure_case_row_in_cursor", return_value=unauth_state),
    ):
        with pytest.raises(InvalidLifecycleStateError, match="Human IDR authorization is required"):
            negotiation_service.submit_idr(
                "PD-1",
                reviewer,
                confirm_human_submission=True,
                idr_reference="IDR-123",
                submission_notes="Submitting without authorization",
            )


def test_cross_tenant_case_access_returns_404():
    app.dependency_overrides[get_current_actor] = lambda: _actor(Role.REVIEWER, org_id=TENANT_B)
    try:
        with patch("backend.app.api.crm.crm_repository.get_crm_case_detail", return_value=None) as get_detail:
            resp = TestClient(app).get("/api/payer-crm/cases/PD-TENANT-A")
        assert resp.status_code == 404
        get_detail.assert_called_once_with("PD-TENANT-A", str(TENANT_B))
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_unauthenticated_crm_case_access_returns_401():
    original = app.dependency_overrides.pop(get_current_actor, None)
    try:
        resp = TestClient(app).get("/api/payer-crm/cases/PD-1")
        assert resp.status_code == 401
    finally:
        if original is not None:
            app.dependency_overrides[get_current_actor] = original


def test_crm_case_detail_and_actions_return_allowed_actions():
    app.dependency_overrides[get_current_actor] = lambda: _actor(Role.REVIEWER)
    detail = _sample_case_detail(neg_status="OPEN")
    try:
        with patch("backend.app.api.crm.crm_repository.get_crm_case_detail", return_value=detail):
            resp = TestClient(app).get("/api/payer-crm/cases/PD-TEST-1")
        assert resp.status_code == 200
        body = resp.json()
        assert "SUBMIT_PAYER_OFFER" in body["allowedActions"]
        assert "RECORD_SETTLEMENT" in body["allowedActions"]
        assert "FAIL_NEGOTIATION" in body["allowedActions"]
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_invalid_dispute_id_rejected_and_missing_case_returns_404():
    app.dependency_overrides[get_current_actor] = lambda: _actor(Role.REVIEWER)
    try:
        client = TestClient(app)
        bad_resp = client.get("/api/payer-crm/cases/invalid$id")
        assert bad_resp.status_code == 400
        with patch("backend.app.api.crm.negotiation_service.open_negotiation", side_effect=CaseNotFoundError("missing")):
            miss_resp = client.post("/api/payer-crm/cases/PD-MISSING/negotiation/open", json={"reason": "Test missing"})
        assert miss_resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_actor, None)
