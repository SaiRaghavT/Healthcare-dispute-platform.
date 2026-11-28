"""Verification that both supported ASGI entry points expose the same application
and all required A01, Remittance, A02, and A03 routes without weakening authentication.
"""
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app as main_app
from backend.app.modules.provider_preidr.api import app as module_app


def test_asgi_entrypoints_expose_identical_app_instance():
    """Both entry points must point to the exact same FastAPI application object."""
    assert main_app is module_app
    assert main_app.title == "Provider Pre-IDR Engine API"


def test_all_required_routes_are_registered():
    """Verify all critical module routes are registered on the application via OpenAPI paths."""
    route_paths = set(main_app.openapi()["paths"].keys())

    # Core System
    assert "/health" in route_paths

    # A01 Claim Intake & Independent Canonical Claims
    assert "/api/v1/provider-preidr/organizations/{provider_id}/claim-submissions" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/claim-imports" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis/history" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/remittance-associations" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/validation" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/duplicate-review" in route_paths
    assert "/api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/registration" not in route_paths
    assert "/api/v1/provider-preidr/claims/intake" in route_paths

    # Remittance Processing
    assert "/api/v1/provider-preidr/remittance-artifacts" in route_paths
    assert "/api/v1/provider-preidr/remittance-associations/pending" in route_paths
    assert "/api/v1/provider-preidr/remittance-associations/decisions" in route_paths
    assert "/api/v1/provider-preidr/remittance-batches" in route_paths

    # A02 Claim Analysis
    assert "/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis" in route_paths
    assert "/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/latest" in route_paths
    assert "/api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/history" in route_paths
    assert "/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis" in route_paths
    assert "/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/latest" in route_paths
    assert "/api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/history" in route_paths
    assert "/api/v1/provider-preidr/analysis/{analysis_id}" in route_paths

    # A03 Underpayment Detection
    assert "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment" in route_paths
    assert "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/latest" in route_paths
    assert "/api/v1/provider-preidr/analysis/{analysis_id}/underpayment/history" in route_paths
    assert "/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment" in route_paths
    assert "/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment/latest" in route_paths
    assert "/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment/history" in route_paths
    assert "/api/v1/provider-preidr/underpayment/{assessment_id}" in route_paths


def test_authentication_not_weakened_on_both_entrypoints(monkeypatch):
    """Unauthenticated requests must be rejected with 401 on both entry points."""
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "test-remittance-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:ingest")

    provider_id = uuid4()
    claim_id = uuid4()
    analysis_id = uuid4()

    client_main = TestClient(main_app)
    client_module = TestClient(module_app)

    protected_endpoints = [
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_id}/claim-imports"),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis"),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link"),
        ("POST", f"/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/remittance-associations"),
        ("GET", f"/api/v1/provider-preidr/organizations/{provider_id}/canonical-claims"),
        ("POST", f"/api/v1/provider-preidr/claim-intakes/{claim_id}/analysis"),
        ("POST", f"/api/v1/provider-preidr/dispute-claims/{claim_id}/analysis"),
        ("GET", f"/api/v1/provider-preidr/analysis/{analysis_id}"),
        ("POST", f"/api/v1/provider-preidr/analysis/{analysis_id}/underpayment"),
        ("POST", f"/api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment"),
        ("POST", "/api/v1/provider-preidr/remittance-artifacts"),
        ("GET", "/api/v1/provider-preidr/remittance-associations/pending"),
    ]

    for method, path in protected_endpoints:
        # Test client_main
        resp_main = client_main.request(method, path)
        assert resp_main.status_code == 401, f"main_app {method} {path} returned {resp_main.status_code}"

        # Test client_module
        resp_mod = client_module.request(method, path)
        assert resp_mod.status_code == 401, f"module_app {method} {path} returned {resp_mod.status_code}"


def test_public_health_route_accessible_on_both_entrypoints():
    """Health check must return 200 without authentication on both entry points."""
    for client in (TestClient(main_app), TestClient(module_app)):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "healthy", "service": "provider-preidr-engine"}
