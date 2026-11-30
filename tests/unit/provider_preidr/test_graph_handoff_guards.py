from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.api.application import app
from backend.app.modules.provider_preidr.graph.nodes import (
    node_a03_underpayment_detection,
    node_a07_batching_intelligence,
)


def test_a03_requires_explicit_invocation_and_a_pinned_snapshot():
    assert node_a03_underpayment_detection({})["underpayment_status"] == "SKIPPED"
    result = node_a03_underpayment_detection({"run_underpayment_detection": True})
    assert result["halt_reason"] == "A02_SNAPSHOT_REQUIRED_FOR_A03"


def test_a07_returns_no_assessment_when_claim_evidence_is_unavailable():
    claim_id = uuid4()
    result = node_a07_batching_intelligence({
        "run_batching_intelligence": True,
        "claim_id": claim_id,
    })
    assert result["batching_status"] == "UNRESOLVED"
    assert result["batching_assessment_id"] is None
    assert not result["batched_groups"]
    assert result["unresolved_batch_claims"][0]["claim_id"] == str(claim_id)


def test_a07_tenant_header_cannot_replace_authentication():
    with TestClient(app) as client:
        for method, suffix in [("GET", ""), ("POST", "/assess"), ("POST", f"/{uuid4()}/review")]:
            response = client.request(
                method, "/api/v1/provider-preidr/batching" + suffix,
                headers={"X-Tenant-ID": str(uuid4())},
            )
            assert response.status_code == 401
