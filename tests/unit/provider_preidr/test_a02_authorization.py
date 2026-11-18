"""Database-free human-authentication tests for A02 execution routes."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.core.database import get_db
from backend.app.main import app
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    SourceClaimNotFoundError,
)
from backend.app.modules.provider_preidr.api import a02_claim_analysis


EXECUTION_PATHS = [
    f"/api/v1/provider-preidr/claim-intakes/{uuid4()}/analysis",
    f"/api/v1/provider-preidr/dispute-claims/{uuid4()}/analysis",
]


@pytest.mark.parametrize("path", EXECUTION_PATHS)
@pytest.mark.parametrize(
    "authorization,configured_scopes,request_headers,status_code",
    [
        (None, "claim-analysis:execute", {}, 401),
        ("Bearer wrong-token", "claim-analysis:execute", {}, 401),
        (
            "Bearer trusted-token",
            "claim-analysis:execute",
            {"X-Remittance-Scopes": "claim-analysis:execute"},
            401,
        ),
    ],
)
def test_a02_execution_rejects_missing_invalid_or_insufficient_auth(
    monkeypatch, path, authorization, configured_scopes, request_headers, status_code
):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "a02-test-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", configured_scopes)
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: None
    try:
        headers = dict(request_headers)
        if authorization is not None:
            headers["Authorization"] = authorization
        with TestClient(app) as client:
            response = client.post(path, headers=headers)
        assert response.status_code == status_code
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


@pytest.mark.parametrize("path", EXECUTION_PATHS)
def test_remittance_client_token_does_not_replace_human_authentication(
    monkeypatch, path
):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "a02-test-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "claim-analysis:execute")

    def no_source(*_args, **_kwargs):
        raise SourceClaimNotFoundError("isolated authorization probe")

    monkeypatch.setattr(a02_claim_analysis, "run_a02_analysis_pipeline", no_source)
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: object()
    try:
        with TestClient(app) as client:
            response = client.post(
                path,
                headers={
                    "Authorization": "Bearer trusted-token",
                    "X-Remittance-Client-ID": "forged-client",
                    "X-Remittance-Scopes": "remittance:admin",
                },
            )
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)
