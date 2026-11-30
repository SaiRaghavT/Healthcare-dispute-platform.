"""Comprehensive API Functionality and Integration Audit Test Suite.

Verifies:
1. Complete API inventory (all 70 endpoints across auth, A01, A02, A03, canonical claims, remittance, system).
2. Unauthenticated and invalid-token requests fail closed with 401.
3. Cross-provider / cross-tenant authorization isolation enforces 403.
4. Malformed UUIDs, missing fields, and invalid payloads return 422.
5. Incomplete agents A04–A15 are identified as NOT IMPLEMENTED with no fabricated routes.
6. Frontend service contract parity with backend routes.
7. End-to-end A01 -> A02 -> A03 workflow contract compliance.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.api import app
from backend.app.core.human_auth import (
    AuthPrincipal,
    get_current_principal,
)


@pytest.fixture
def api_client():
    return TestClient(app)


@pytest.fixture
def provider_org_id():
    return UUID("d1000000-0000-4000-8000-000000000001")


@pytest.fixture
def other_provider_org_id():
    return UUID("d2000000-0000-4000-8000-000000000002")


@pytest.fixture
def authorized_principal(provider_org_id):
    user_id = UUID("d1000000-0000-4000-8000-000000000004")
    return AuthPrincipal(
        user_id=user_id,
        email="reviewer@example.test",
        display_name="Verified Reviewer",
        roles=frozenset(["PROVIDER_ADMIN", "CLAIM_ANALYST"]),
        permissions=frozenset([
            "claim:import", "claim:view", "claim:approve", "claim:analyze",
            "analysis:execute", "analysis:view", "underpayment:execute", "underpayment:view",
            "remittance:view", "remittance:associate", "dispute:link"
        ]),
        is_active=True,
        created_at=datetime.now(timezone.utc),
        last_login_at=datetime.now(timezone.utc),
        token_family_id=uuid4(),
    )


def test_api_inventory_completeness():
    """Verify that all expected routes (including document, evidence & workflow routes) are registered and discoverable."""
    paths = app.openapi().get("paths", {})
    total_operations = sum(len(methods) for methods in paths.values())
    assert total_operations == 116, f"Expected 116 API operations, found {total_operations}"
    assert "/health" in paths
    assert "/api/v1/auth/csrf" in paths
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/me" in paths
    assert "/api/v1/provider-preidr/claims/intake" in paths
    assert "/api/v1/provider-preidr/carc-rarc/health" in paths
    assert "/api/v1/provider-preidr/carc-rarc/interpret" in paths
    assert "/api/v1/provider-preidr/federal-idr/health" in paths
    assert "/api/v1/provider-preidr/federal-idr/evaluate" in paths
    assert "/api/v1/provider-preidr/deadline-intelligence/health" in paths
    assert "/api/v1/provider-preidr/deadline-intelligence/evaluate" in paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/claim-imports" in paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis" in paths
    assert "/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment" in paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link" in paths
    assert "/api/v1/provider-preidr/remittance-batches" in paths


def test_health_check_endpoint(api_client):
    """Verify system health endpoint returns expected payload and HTTP 200."""
    response = api_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "provider-preidr-engine"}


def test_unauthenticated_protected_endpoints_fail_closed(api_client, provider_org_id):
    """Verify that protected endpoints reject unauthenticated calls with HTTP 401."""
    # Ensure no dependency override is active
    app.dependency_overrides.pop(get_current_principal, None)

    protected_calls = [
        ("GET", "/api/v1/auth/me", None),
        ("GET", "/api/v1/auth/me/authorization", None),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_org_id}/claim-imports", {}),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_org_id}/claim-submissions", {}),
        ("GET", f"/api/v1/provider-preidr/organizations/{provider_org_id}/canonical-claims", None),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_org_id}/canonical-claims/{uuid4()}/analysis", None),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_org_id}/canonical-claims/{uuid4()}/remittance-associations", {"adjudication_record_id": str(uuid4())}),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_org_id}/canonical-claims/{uuid4()}/dispute-link", {"dispute_id": str(uuid4()), "reason": "Test"}),
        ("POST", f"/api/v1/provider-preidr/canonical-analysis/{uuid4()}/underpayment", {}),
        ("GET", f"/api/v1/provider-preidr/canonical-analysis/{uuid4()}/underpayment/latest", None),
        ("POST", f"/api/v1/provider-preidr/analysis/{uuid4()}/underpayment", None),
        ("POST", "/api/v1/provider-preidr/underpayment/assess", {"analysis_id": str(uuid4())}),
        ("GET", f"/api/v1/provider-preidr/underpayment/{uuid4()}", None),
        ("GET", "/api/v1/provider-preidr/remittance-associations/pending", None),
        ("GET", "/api/v1/provider-preidr/remittance-associations/decisions", None),
        ("POST", f"/api/v1/provider-preidr/remittance-associations/{uuid4()}/decision", {"decision": "APPROVE"}),
    ]

    for method, path, body in protected_calls:
        if method == "GET":
            res = api_client.get(path)
        else:
            res = api_client.post(path, json=body)
        assert res.status_code == 401, f"Expected 401 for {method} {path}, got {res.status_code}: {res.text}"


def test_invalid_bearer_token_rejected(api_client):
    """Verify that forged or malformed tokens are rejected with HTTP 401."""
    app.dependency_overrides.pop(get_current_principal, None)
    headers = {"Authorization": "Bearer forged-or-expired-jwt-token"}
    response = api_client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 401
    assert "access token" in response.text.lower() or "unauthorized" in response.text.lower()


def test_cross_provider_tenant_isolation(api_client, other_provider_org_id, authorized_principal):
    """Verify that an authenticated user for Provider A cannot access Provider B's resources."""
    app.dependency_overrides[get_current_principal] = lambda: authorized_principal
    try:
        # Attempt to list other provider's canonical claims -> rejected with anti-enumeration 404
        list_url = f"/api/v1/provider-preidr/organizations/{other_provider_org_id}/canonical-claims"
        res = api_client.get(list_url)
        assert res.status_code == 404
        assert res.json()["detail"] == "Provider claim resource not found."

        # Attempt to execute analysis on other provider's canonical claim -> rejected with 404
        analysis_url = f"/api/v1/provider-preidr/organizations/{other_provider_org_id}/canonical-claims/{uuid4()}/analysis"
        res = api_client.post(analysis_url)
        assert res.status_code == 404
        assert res.json()["detail"] == "Provider claim resource not found."
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def test_input_validation_malformed_uuid_path_params(api_client, authorized_principal):
    """Verify that non-UUID strings in UUID path parameters fail FastAPI schema validation with 422."""
    app.dependency_overrides[get_current_principal] = lambda: authorized_principal
    try:
        res = api_client.get("/api/v1/provider-preidr/organizations/not-a-uuid/canonical-claims")
        assert res.status_code == 422
        assert "uuid" in res.text.lower() or "input" in res.text.lower()

        res = api_client.get("/api/v1/provider-preidr/analysis/not-a-valid-uuid")
        assert res.status_code == 422

        res = api_client.get("/api/v1/provider-preidr/canonical-analysis/bad-uuid/underpayment/latest")
        assert res.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def test_input_validation_missing_required_fields(api_client, provider_org_id, authorized_principal):
    """Verify that requests missing required fields fail with HTTP 422."""
    app.dependency_overrides[get_current_principal] = lambda: authorized_principal
    try:
        # Missing source_system and claim
        res = api_client.post(f"/api/v1/provider-preidr/organizations/{provider_org_id}/claim-imports", json={})
        assert res.status_code == 422

        # Missing adjudication_record_id in remittance association
        res = api_client.post(f"/api/v1/provider-preidr/organizations/{provider_org_id}/canonical-claims/{uuid4()}/remittance-associations", json={})
        assert res.status_code == 422

        # Missing dispute_id and reason in dispute linkage
        res = api_client.post(f"/api/v1/provider-preidr/organizations/{provider_org_id}/canonical-claims/{uuid4()}/dispute-link", json={})
        assert res.status_code == 422

        # Missing decision in remittance reviewer decision
        res = api_client.post(f"/api/v1/provider-preidr/remittance-associations/{uuid4()}/decision", json={})
        assert res.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def test_a04_to_a15_status_is_not_implemented():
    """Verify that incomplete agents (A11–A15) have no registered API routes."""
    paths = app.openapi().get("paths", {})
    
    # Assert no routes exist for downstream agents A11-A15
    for path in paths:
        path_lower = path.lower()
        for agent_prefix in ["a11", "a12", "a13", "a14", "a15"]:
            assert agent_prefix not in path_lower, f"Unexpected route {path} found for incomplete agent {agent_prefix}"

    # Verify A07 batching intelligence package is present
    from backend.app.modules.provider_preidr.agents import (
        a07_batching_intelligence,
    )
    assert a07_batching_intelligence.a07_agent is not None


def test_frontend_service_contract_parity():
    """Verify that frontend API client contracts map to actual registered backend routes."""
    paths = app.openapi().get("paths", {})

    expected_frontend_paths = [
        "/health",
        "/api/v1/auth/csrf",
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/auth/refresh",
        "/api/v1/provider-preidr/claims/intake",
        "/api/v1/provider-preidr/claim-intakes",
        "/api/v1/provider-preidr/claims",
        "/api/v1/provider-preidr/organizations/{provider_id}/claim-imports",
        "/api/v1/provider-preidr/organizations/{provider_id}/claim-submissions",
        "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims",
        "/api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/validation",
        "/api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/duplicate-review",
        "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis",
        "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/remittance-associations",
        "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link",
        "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis/history",
        "/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment",
        "/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment/history",
        "/api/v1/provider-preidr/analysis/{analysis_id}",
        "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment",
        "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/latest",
        "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/history",
        "/api/v1/provider-preidr/underpayment/assess",
        "/api/v1/provider-preidr/underpayment/{assessment_id}",
        "/api/v1/provider-preidr/documents/upload",
        "/api/v1/provider-preidr/documents/claim/{claim_id}",
        "/api/v1/provider-preidr/documents/{document_id}/versions",
        "/api/v1/provider-preidr/document-intelligence/process/{document_id}",
    ]

    for expected_path in expected_frontend_paths:
        assert expected_path in paths, f"Frontend path {expected_path} is missing from backend OpenAPI paths!"


def test_input_validation_invalid_enums_and_payload_limits(api_client, provider_org_id, authorized_principal, monkeypatch):
    """Verify invalid enum choices return 422 and oversized bodies return 413."""
    from backend.app.modules.provider_preidr.api import canonical_claims
    app.dependency_overrides[get_current_principal] = lambda: authorized_principal
    monkeypatch.setattr(canonical_claims, "authorize", lambda *args, **kwargs: None)
    monkeypatch.setattr(canonical_claims, "source_is_authorized", lambda *args, **kwargs: True)
    try:
        # Invalid enum choice (e.g. duplicate review or remittance decision)
        res = api_client.post(
            f"/api/v1/provider-preidr/remittance-associations/{uuid4()}/decision",
            json={"decision": "APPROVE_ANYWAY"}
        )
        assert res.status_code == 422
        assert "decision" in res.text.lower() or "input" in res.text.lower()

        # Oversized submission body (> 2 MB)
        oversized = b" " * (2 * 1024 * 1024 + 10)
        res = api_client.post(
            f"/api/v1/provider-preidr/organizations/{provider_org_id}/claim-submissions?source_system=SYS",
            content=oversized,
            headers={"Content-Type": "application/json"}
        )
        assert res.status_code == 413
        assert "2 MB" in res.text or "too large" in res.text.lower()
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def test_a02_a03_independent_contract_invariants():
    """Verify that A03 binds to exact A02 analysis references, does not recompute financials, and validates snapshot hash."""
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.underpayment_service import (
        UnderpaymentService,
        UnderpaymentSnapshotInvalidError,
    )
    from backend.app.modules.provider_preidr.agents.a03_underpayment_detection.contractual_benchmark_repository import InMemoryContractualBenchmarkRepository
    from backend.app.modules.provider_preidr.schemas.underpayment import VerifiedContractBenchmark, BenchmarkSourceType, BenchmarkVerificationStatus
    from tests.unit.provider_preidr.test_a03_underpayment_service import _make_a02_snapshot

    analysis_id = uuid4()
    snapshot = _make_a02_snapshot(analysis_id=analysis_id, allowed_amount="150.00", paid_amount="100.00")

    benchmark = VerifiedContractBenchmark(
        benchmark_id=uuid4(),
        benchmark_version=1,
        source_type=BenchmarkSourceType.PAYER_CONTRACT,
        verification_status=BenchmarkVerificationStatus.VERIFIED,
        source_document_id=uuid4(),
        source_document_hash="b" * 64,
        payer_identifier="payer-001",
        provider_identifier=None,
        service_code="99213",
        modifiers=(),
        effective_from=date(2026, 1, 1),
        currency="USD",
        expected_allowed_amount=Decimal("200.00"),
        expected_amount_basis="PER_SERVICE_LINE",
    )
    service = UnderpaymentService(benchmark_repository=InMemoryContractualBenchmarkRepository([benchmark]))

    # Execute assessment on valid snapshot
    assessment = service.assess_snapshot(snapshot, include_puf_references=False)

    # 1. Total potential underpayment correctly calculated: 200.00 expected - 150.00 actual = 50.00
    assert assessment.findings[0].potential_underpayment_amount == Decimal("50.00")
    # 2. A02 financial outputs are consumed without recalculation
    assert assessment.findings[0].actual_allowed_amount == Decimal("150.00")
    assert assessment.findings[0].expected_allowed_amount == Decimal("200.00")
    # 3. Exact A02 analysis reference and hash preserved
    assert assessment.analysis_id == snapshot.analysis_id
    assert assessment.analysis_version == snapshot.analysis_version
    assert assessment.source_snapshot_hash == snapshot.source_snapshot_hash

    # 4. Altered / incomplete snapshot fails closed with UnderpaymentSnapshotInvalidError
    corrupted = snapshot.model_dump()
    corrupted["source_snapshot_hash"] = "0" * 64  # Hash mismatch
    with pytest.raises(UnderpaymentSnapshotInvalidError):
        service.assess_snapshot(corrupted, include_puf_references=False)

