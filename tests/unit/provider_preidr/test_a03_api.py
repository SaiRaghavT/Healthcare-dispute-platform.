"""Unit and integration tests for A03 Underpayment Detection REST API endpoints."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi import status
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.core.human_auth import AuthPrincipal, get_current_principal
from backend.app.core.database import get_db, get_session_factory
from backend.app.main import app
from backend.app.modules.provider_preidr.models.underpayment import (
    UnderpaymentAssessment,
    UnderpaymentFindingRecord,
)
from backend.app.modules.provider_preidr.schemas.underpayment import (
    UnderpaymentAssessmentDetailResponse,
    UnderpaymentAssessmentHistoryResponse,
    UnderpaymentAssessmentResponse,
    UnderpaymentAssessmentStatus,
    UnderpaymentFinding,
    UnderpaymentFindingType,
    EvidenceConfidence,
)
from backend.app.modules.provider_preidr.services.auth_audit.business_audit_service import (
    BusinessAuditEventType,
)


@pytest.fixture(autouse=True)
def isolated_failure_audit_factory(monkeypatch):
    """Unit error paths must never fall through to application DB settings."""
    from backend.app.modules.provider_preidr.api import a03_underpayment as api
    audit_db = MagicMock(spec=Session)
    monkeypatch.setattr(api, "get_session_factory", lambda: lambda: audit_db)
    return audit_db


def _mock_principal(
    *,
    user_id: UUID | None = None,
    permissions: frozenset[str] = frozenset({"underpayment:execute", "underpayment:view"}),
    roles: frozenset[str] = frozenset({"PROVIDER"}),
) -> AuthPrincipal:
    now = datetime.now(timezone.utc)
    return AuthPrincipal(
        user_id=user_id or uuid4(),
        email="provider_admin@example.com",
        display_name="Dr. Jane Provider",
        roles=roles,
        permissions=permissions,
        is_active=True,
        created_at=now,
        last_login_at=now,
        token_family_id=uuid4(),
    )


def test_success_audit_is_valid_and_atomic_with_assessment(monkeypatch):
    from types import SimpleNamespace
    from backend.app.modules.provider_preidr.api import a03_underpayment as api
    analysis_id, provider = uuid4(), uuid4()
    persisted = _create_mock_orm_assessment(analysis_id, provider)
    db = MagicMock(spec=Session)
    monkeypatch.setattr(api, "_authorize_a03_claim_owner", lambda *args, **kwargs: provider)
    monkeypatch.setattr(api.UnderpaymentService, "assess_by_analysis_id", lambda *args, **kwargs: _create_mock_assessment_response(analysis_id))
    monkeypatch.setattr(api, "persist_underpayment_assessment", lambda *args, **kwargs: (persisted, False))
    monkeypatch.setattr(api, "get_session_factory", lambda: pytest.fail("Success audit must share the request transaction"))
    result = api._execute_a03_for_analysis(
        analysis_id, SimpleNamespace(headers={}, client=None), _mock_principal(), db, False,
    )
    assert result.assessment_id == persisted.assessment_id
    audit = db.add.call_args.args[0]
    assert audit.resource_type == "ANALYSIS" and audit.resource_id == analysis_id
    assert audit.details["finding_count"] == 1
    assert "total_potential_underpayment" not in audit.details
    db.commit.assert_called_once()
    assert [call[0] for call in db.mock_calls].index("flush") < [call[0] for call in db.mock_calls].index("commit")


def test_failure_audit_is_sanitized_and_write_failure_is_not_suppressed(isolated_failure_audit_factory):
    from types import SimpleNamespace
    from backend.app.modules.provider_preidr.api import a03_underpayment as api
    db = isolated_failure_audit_factory
    kwargs = dict(user_id=uuid4(), organization_id=uuid4(), resource_id=uuid4(),
                  request=SimpleNamespace(headers={}, client=None), error=ValueError("sensitive source details"))
    api._record_failed_execution(**kwargs)
    audit = db.add.call_args.args[0]
    assert audit.resource_type == "ANALYSIS"
    assert audit.details == {"failure_code": "UNDERPAYMENT_EXECUTION_FAILED"}
    assert "sensitive" not in repr(audit.details)
    db.commit.side_effect = RuntimeError("audit write failed")
    with pytest.raises(RuntimeError, match="audit write failed"):
        api._record_failed_execution(**kwargs)
    db.rollback.assert_called_once()


def _create_mock_assessment_response(
    analysis_id: UUID,
    *,
    assessment_id: UUID | None = None,
    assessment_version: int = 1,
    total_underpayment: Decimal = Decimal("150.00"),
) -> UnderpaymentAssessmentResponse:
    now = datetime.now(timezone.utc)
    aid = assessment_id or uuid4()
    return UnderpaymentAssessmentResponse(
        assessment_id=aid,
        status=UnderpaymentAssessmentStatus.COMPLETED,
        analysis_id=analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        findings=(
            UnderpaymentFinding(
                finding_id=uuid4(),
                finding_type=UnderpaymentFindingType.POTENTIAL_UNDERPAYMENT,
                evidence_confidence=EvidenceConfidence.HIGH,
                analysis_id=analysis_id,
                analysis_version=1,
                source_snapshot_hash="a" * 64,
                line_number=1,
                benchmark_id=uuid4(),
                benchmark_version=1,
                currency="USD",
                expected_allowed_amount=Decimal("300.00"),
                actual_allowed_amount=Decimal("150.00"),
                actual_paid_amount=Decimal("100.00"),
                potential_underpayment_amount=Decimal("150.00"),
                explanation="Contract allowed amount exceeds actual allowed amount",
                evidence_references=("BENCHMARK:CONTRACT:2026",),
                requires_human_review=True,
            ),
        ),
        reference_signals=(),
        summary="A03 underpayment assessment completed.",
        limitations=(),
        assessed_at=now,
        federal_idr_eligibility_assessed=False,
    )


def _create_mock_orm_assessment(
    analysis_id: UUID,
    provider_org_id: UUID,
    *,
    assessment_id: UUID | None = None,
    assessment_version: int = 1,
    is_latest: bool = True,
) -> UnderpaymentAssessment:
    now = datetime.now(timezone.utc)
    aid = assessment_id or uuid4()
    assessment = UnderpaymentAssessment(
        assessment_id=aid,
        analysis_id=analysis_id,
        provider_organization_id=provider_org_id,
        assessment_version=assessment_version,
        is_latest=is_latest,
        assessment_status="COMPLETED",
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        currency="USD",
        total_potential_underpayment=Decimal("150.00"),
        finding_counts={"POTENTIAL_UNDERPAYMENT": 1, "PAYMENT_VARIANCE": 0, "INSUFFICIENT_EVIDENCE": 0},
        summary="A03 underpayment assessment completed.",
        limitations=[],
        reference_signals=[],
        assessment_details={},
        federal_idr_eligibility_assessed=False,
        assessed_at=now,
        created_at=now,
    )
    finding = UnderpaymentFindingRecord(
        finding_id=uuid4(),
        assessment_id=aid,
        line_number=1,
        finding_type="POTENTIAL_UNDERPAYMENT",
        evidence_confidence="HIGH",
        analysis_id=analysis_id,
        analysis_version=1,
        source_snapshot_hash="a" * 64,
        currency="USD",
        expected_allowed_amount=Decimal("300.00"),
        actual_allowed_amount=Decimal("150.00"),
        actual_paid_amount=Decimal("100.00"),
        potential_underpayment_amount=Decimal("150.00"),
        explanation="Contract allowed amount exceeds actual allowed amount",
        evidence_references=["BENCHMARK:CONTRACT:2026"],
        requires_human_review=True,
        created_at=now,
    )
    assessment.findings = [finding]
    return assessment


# ============================================================================
# 1. OPENAPI SPECIFICATION TESTS
# ============================================================================

def test_openapi_contains_all_a03_endpoints():
    """Verify that FastAPI's OpenAPI generator documents all A03 operations."""
    schema = app.openapi()
    paths = schema["paths"]

    expected_routes = [
        "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment",
        "/api/v1/provider-preidr/underpayment/assess",
        "/api/v1/provider-preidr/underpayment/{assessment_id}",
        "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/latest",
        "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/history",
    ]

    for route in expected_routes:
        assert route in paths, f"Route '{route}' missing from OpenAPI paths"

    # Verify tags and response schemas
    exec_path = paths["/api/v1/provider-preidr/analysis/{analysis_id}/underpayment"]
    assert "post" in exec_path
    assert "A03 - Underpayment Detection" in exec_path["post"]["tags"]
    assert "200" in exec_path["post"]["responses"]

    get_path = paths["/api/v1/provider-preidr/underpayment/{assessment_id}"]
    assert "get" in get_path
    assert "A03 - Underpayment Detection" in get_path["get"]["tags"]


# ============================================================================
# 2. AUTHENTICATION & PERMISSION TESTS
# ============================================================================

def test_execute_underpayment_unauthenticated():
    """Executing A03 without authentication must return 401 Unauthorized."""
    app.dependency_overrides.clear()
    with TestClient(app) as client:
        analysis_id = uuid4()
        response = client.post(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_execute_underpayment_forbidden_missing_execute_permission():
    """Executing A03 with underpayment:view but missing underpayment:execute must return 403."""
    principal = _mock_principal(permissions=frozenset({"underpayment:view"}))
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        with TestClient(app) as client:
            analysis_id = uuid4()
            response = client.post(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment")
            assert response.status_code == status.HTTP_403_FORBIDDEN
            assert response.json()["detail"]["code"] == "INSUFFICIENT_PERMISSION"
    finally:
        app.dependency_overrides.clear()


def test_retrieve_assessment_unauthenticated():
    """Retrieving an assessment without credentials must return 401."""
    app.dependency_overrides.clear()
    with TestClient(app) as client:
        assessment_id = uuid4()
        response = client.get(f"/api/v1/provider-preidr/underpayment/{assessment_id}")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_retrieve_assessment_forbidden_missing_view_permission():
    """Retrieving an assessment when lacking underpayment:view must return 403."""
    principal = _mock_principal(permissions=frozenset({"underpayment:execute"}))
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        with TestClient(app) as client:
            assessment_id = uuid4()
            response = client.get(f"/api/v1/provider-preidr/underpayment/{assessment_id}")
            assert response.status_code == status.HTTP_403_FORBIDDEN
            assert response.json()["detail"]["code"] == "INSUFFICIENT_PERMISSION"
    finally:
        app.dependency_overrides.clear()


# ============================================================================
# 3. TENANT ISOLATION & MEMBERSHIP AUTHORIZATION TESTS
# ============================================================================

def test_execute_underpayment_forbidden_inactive_membership():
    """If user's organization membership is inactive or unauthorized, access is denied (404/403)."""
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=uuid4(),
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=False,
            ),
            TestClient(app) as client,
        ):
            analysis_id = uuid4()
            response = client.post(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment")
            assert response.status_code == status.HTTP_404_NOT_FOUND
    finally:
        app.dependency_overrides.clear()


def test_retrieve_assessment_by_id_cross_tenant_denied():
    """Accessing an assessment belonging to another provider organization must return 404."""
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)
    mock_db.scalar.return_value = uuid4()  # Foreign org id

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=False,
            ),
            TestClient(app) as client,
        ):
            assessment_id = uuid4()
            response = client.get(f"/api/v1/provider-preidr/underpayment/{assessment_id}")
            assert response.status_code == status.HTTP_404_NOT_FOUND
    finally:
        app.dependency_overrides.clear()


# ============================================================================
# 4. EXECUTION & PERSISTENCE ENDPOINT TESTS
# ============================================================================

def test_execute_underpayment_success():
    """Successful explicit A03 execution returns complete persisted assessment and audit details."""
    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)
    mock_assessment_resp = _create_mock_assessment_response(analysis_id)
    mock_orm = _create_mock_orm_assessment(analysis_id, provider_org_id, assessment_id=mock_assessment_resp.assessment_id)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=True,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.UnderpaymentService.assess_by_analysis_id",
                return_value=mock_assessment_resp,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.persist_underpayment_assessment",
                return_value=(mock_orm, False),
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.record_business_audit_event",
            ) as mock_audit,
            TestClient(app) as client,
        ):
            response = client.post(
                f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment",
                headers={"X-Request-ID": "test-req-1234"},
            )
            assert response.status_code == status.HTTP_200_OK
            data = response.json()

            # Verify response schema fields
            assert data["assessment_id"] == str(mock_orm.assessment_id)
            assert data["analysis_id"] == str(analysis_id)
            assert data["analysis_version"] == 1
            assert data["assessment_version"] == 1
            assert data["is_latest"] is True
            assert data["assessment_status"] == "COMPLETED"
            assert data["status"] == "COMPLETED"
            assert data["total_potential_underpayment"] == "150.00"
            assert data["currency"] == "USD"
            assert len(data["findings"]) == 1
            assert data["findings"][0]["finding_type"] == "POTENTIAL_UNDERPAYMENT"
            assert data["federal_idr_eligibility_assessed"] is False

            # Verify audit event was logged
            assert mock_audit.called
            call_kwargs = mock_audit.call_args[1]
            assert call_kwargs["event_type"] == BusinessAuditEventType.A03_UNDERPAYMENT_ASSESSMENT_EXECUTED
            assert call_kwargs["organization_id"] == provider_org_id
    finally:
        app.dependency_overrides.clear()


def test_execute_underpayment_via_body_payload():
    """Alternative POST endpoint /underpayment/assess accepts UnderpaymentAssessmentRequest payload."""
    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)
    mock_assessment_resp = _create_mock_assessment_response(analysis_id)
    mock_orm = _create_mock_orm_assessment(analysis_id, provider_org_id, assessment_id=mock_assessment_resp.assessment_id)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=True,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.UnderpaymentService.assess_by_analysis_id",
                return_value=mock_assessment_resp,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.persist_underpayment_assessment",
                return_value=(mock_orm, False),
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.record_business_audit_event",
            ),
            TestClient(app) as client,
        ):
            response = client.post(
                "/api/v1/provider-preidr/underpayment/assess",
                json={"analysis_id": str(analysis_id)},
            )
            assert response.status_code == status.HTTP_200_OK
            assert response.json()["analysis_id"] == str(analysis_id)
    finally:
        app.dependency_overrides.clear()


def test_execute_underpayment_analysis_not_found():
    """Executing A03 on a non-existent A02 analysis returns 404 Not Found."""
    from backend.app.modules.provider_preidr.services.A03_underpayment_detection.claim_owner_resolution import ClaimOwnerNotFoundError

    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                side_effect=ClaimOwnerNotFoundError("A02 analysis was not found."),
            ),
            TestClient(app) as client,
        ):
            analysis_id = uuid4()
            response = client.post(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment")
            assert response.status_code == status.HTTP_404_NOT_FOUND
    finally:
        app.dependency_overrides.clear()


def test_execute_underpayment_invalid_or_corrupted_snapshot():
    """Executing A03 when snapshot validation fails returns 400 Bad Request."""
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import (
        UnderpaymentSnapshotInvalidError,
    )

    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=True,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.UnderpaymentService.assess_by_analysis_id",
                side_effect=UnderpaymentSnapshotInvalidError("A02 analysis status is 'FAILED'"),
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.record_business_audit_event",
            ),
            TestClient(app) as client,
        ):
            response = client.post(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment")
            assert response.status_code == status.HTTP_400_BAD_REQUEST
            assert "FAILED" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()


# ============================================================================
# 5. RETRIEVAL ENDPOINT TESTS
# ============================================================================

def test_retrieve_assessment_by_id_success():
    """Retrieve an assessment by its primary key UUID."""
    assessment_id = uuid4()
    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)
    mock_orm = _create_mock_orm_assessment(analysis_id, provider_org_id, assessment_id=assessment_id)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment._authorize_a03_assessment_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.get_underpayment_assessment_by_id",
                return_value=mock_orm,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.record_business_audit_event",
            ) as mock_audit,
            TestClient(app) as client,
        ):
            response = client.get(f"/api/v1/provider-preidr/underpayment/{assessment_id}")
            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["assessment_id"] == str(assessment_id)
            assert data["analysis_id"] == str(analysis_id)
            assert mock_audit.called
    finally:
        app.dependency_overrides.clear()


def test_retrieve_latest_assessment_for_analysis_success():
    """Retrieve active latest assessment version for a claim analysis."""
    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)
    mock_orm = _create_mock_orm_assessment(analysis_id, provider_org_id, assessment_version=2, is_latest=True)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=True,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.get_latest_assessment_for_analysis",
                return_value=mock_orm,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.record_business_audit_event",
            ),
            TestClient(app) as client,
        ):
            response = client.get(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/latest")
            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["analysis_id"] == str(analysis_id)
            assert data["assessment_version"] == 2
            assert data["is_latest"] is True
    finally:
        app.dependency_overrides.clear()


def test_retrieve_latest_assessment_not_found():
    """When no assessment exists for an analysis, latest endpoint returns 404."""
    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=True,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.get_latest_assessment_for_analysis",
                return_value=None,
            ),
            TestClient(app) as client,
        ):
            response = client.get(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/latest")
            assert response.status_code == status.HTTP_404_NOT_FOUND
    finally:
        app.dependency_overrides.clear()


def test_retrieve_assessment_history_for_analysis_success():
    """Retrieve versioned history in descending order."""
    analysis_id = uuid4()
    provider_org_id = uuid4()
    principal = _mock_principal()
    mock_db = MagicMock(spec=Session)

    orm_v2 = _create_mock_orm_assessment(analysis_id, provider_org_id, assessment_version=2, is_latest=True)
    orm_v1 = _create_mock_orm_assessment(analysis_id, provider_org_id, assessment_version=1, is_latest=False)

    app.dependency_overrides[get_current_principal] = lambda: principal
    app.dependency_overrides[get_db] = lambda: mock_db
    try:
        with (
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.resolve_analysis_owner",
                return_value=provider_org_id,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.organization_membership_allows_a03",
                return_value=True,
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.list_assessment_history_for_analysis",
                return_value=[orm_v2, orm_v1],
            ),
            patch(
                "backend.app.modules.provider_preidr.api.a03_underpayment.record_business_audit_event",
            ),
            TestClient(app) as client,
        ):
            response = client.get(f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/history")
            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["analysis_id"] == str(analysis_id)
            assert data["total"] == 2
            assert len(data["items"]) == 2
            assert data["items"][0]["assessment_version"] == 2
            assert data["items"][0]["is_latest"] is True
            assert data["items"][1]["assessment_version"] == 1
            assert data["items"][1]["is_latest"] is False
    finally:
        app.dependency_overrides.clear()


# ============================================================================
# 6. ARCHITECTURAL BOUNDARY: A02 DOES NOT AUTOMATICALLY TRIGGER A03
# ============================================================================

def test_a02_does_not_automatically_invoke_a03():
    """Verify that A02 execution logic does not import, trigger, or invoke A03."""
    import inspect
    from backend.app.modules.provider_preidr.agents.a02_claim_analysis import analysis_orchestrator
    from backend.app.modules.provider_preidr.agents.a02_claim_analysis import analysis_persistence

    a02_orch_source = inspect.getsource(analysis_orchestrator)
    a02_pers_source = inspect.getsource(analysis_persistence)

    # A02 must not know about A03 underpayment detection
    assert "underpayment" not in a02_orch_source.lower()
    assert "a03" not in a02_orch_source.lower()
    assert "underpayment" not in a02_pers_source.lower()
    assert "a03" not in a02_pers_source.lower()

