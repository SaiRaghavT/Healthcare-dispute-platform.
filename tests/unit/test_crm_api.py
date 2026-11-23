from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient

from backend.app.core.authorization import AuthenticatedActor, Role, get_current_actor
from backend.app.core.llm.llm_config import LLMConfig
from backend.app.main import app


TEST_ORGANIZATION_ID = UUID("00000000-0000-0000-0000-000000000001")


def _actor():
    return AuthenticatedActor(
        issuer="https://test-identity.example",
        subject="crm-test-reviewer",
        organization_id=TEST_ORGANIZATION_ID,
        role=Role.REVIEWER,
    )


def test_crm_dispute_list_returns_tenant_scoped_persisted_workflow_summary():
    app.dependency_overrides[get_current_actor] = _actor
    expected = [{
        "id": "PD-CRM-1",
        "claimId": "CLM-CRM-1",
        "provider": "Example Provider",
        "member": "Example Member",
        "serviceDate": "2026-10-15",
        "receivedDate": "2026-10-16",
        "deadline": "2027-01-01",
        "assignedUser": "Reviewer",
        "amount": "100.00",
        "billedAmount": "500.00",
        "allowedAmount": "400.00",
        "paidAmount": "350.00",
        "adjustments": "50.00",
        "memberResponsibility": "0.00",
        "reason": "Payment review",
        "currentStage": "Pre-IDR Review",
        "status": "PENDING_REVIEW",
        "priority": "Normal",
        "claimType": "PROFESSIONAL",
        "placeOfService": "11",
        "claimReviewComplete": False,
        "claimRecordId": "00000000-0000-0000-0000-000000000088",
        "workflowId": "00000000-0000-0000-0000-000000000099",
        "workflowStatus": "COMPLETED",
        "agentStatus": {"PY-01": "COMPLETED"},
    }]
    try:
        with patch(
            "backend.app.api.crm.dispute_repository.list_crm_disputes",
            return_value=expected,
        ) as list_disputes:
            response = TestClient(app).get(
                "/api/payer-crm/disputes?limit=25&offset=5"
            )

        assert response.status_code == 200
        assert response.json() == {
            "disputes": expected,
            "limit": 25,
            "offset": 5,
            "has_more": False,
        }
        list_disputes.assert_called_once_with(
            str(TEST_ORGANIZATION_ID), limit=25, offset=5
        )
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_dispute_list_fails_closed_on_database_error():
    app.dependency_overrides[get_current_actor] = _actor
    try:
        with patch(
            "backend.app.api.crm.dispute_repository.list_crm_disputes",
            side_effect=RuntimeError("sensitive database details"),
        ):
            response = TestClient(app).get("/api/payer-crm/disputes")
        assert response.status_code == 503
        assert response.json()["detail"] == "CRM disputes are temporarily unavailable."
        assert "sensitive" not in response.text
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_dispute_list_rejects_out_of_range_page_size():
    app.dependency_overrides[get_current_actor] = _actor
    try:
        response = TestClient(app).get("/api/payer-crm/disputes?limit=201")
        assert response.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_llm_status_never_returns_api_key():
    app.dependency_overrides[get_current_actor] = _actor
    config = LLMConfig(
        enabled=True,
        provider="mock",
        model="mock-preidr-v1",
        api_key="test-secret-key",
    )
    try:
        with patch("backend.app.api.crm.get_llm_config", return_value=config):
            response = TestClient(app).get("/api/payer-crm/llm-status")
        assert response.status_code == 200
        assert response.json()["status"] == "configured"
        assert response.json()["key_configured"] is True
        assert "test-secret-key" not in response.text
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


def test_crm_llm_status_reports_missing_provider_key_without_leaking_it():
    app.dependency_overrides[get_current_actor] = _actor
    config = LLMConfig(
        enabled=True,
        provider="openai",
        model="supported-model",
        api_key=None,
    )
    try:
        with patch("backend.app.api.crm.get_llm_config", return_value=config):
            response = TestClient(app).get("/api/payer-crm/llm-status")
        assert response.status_code == 200
        assert response.json()["status"] == "invalid"
        assert response.json()["key_configured"] is False
        assert "api_key" not in response.text.lower()
    finally:
        app.dependency_overrides.pop(get_current_actor, None)
