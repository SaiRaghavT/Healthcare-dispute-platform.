import hashlib
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from types import SimpleNamespace
from uuid import UUID, uuid4

from backend.app.modules.provider_preidr.api import app
from backend.app.core.database import get_db
from backend.app.modules.provider_preidr.api.remittance import (
    AuthenticatedClient,
    create_remittance_batch,
    reconcile_persisted_transaction,
    require_remittance_token,
)
from backend.app.modules.provider_preidr.services.remittance.remittance_persistence import (
    CorrectionLineageConflict,
)
from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import (
    LocalProtectedArtifactStore,
)
from backend.app.modules.provider_preidr.schemas.remittance import ProtectedArtifactRef


def _valid_835_bytes():
    isa_fields = [
        "00", "".ljust(10), "00", "".ljust(10), "ZZ", "SENDER".ljust(15),
        "ZZ", "RECEIVER".ljust(15), "260101", "1200", "^", "00501",
        "000000001", "0", "T", ":",
    ]
    return (
        "ISA*" + "*".join(isa_fields) + "~"
        "GS*HP*SENDER*RECEIVER*20260101*1200*1*X*005010X221A1~"
        "ST*835*0001*005010X221A1~BPR*I*0*C*CHK~"
        "N1*PR*Test Payer*XV*PAY-1~N1*PE*Test Provider*XX*NPI-1~"
        "CLP*PAT-1*1*100.00*80.00*20.00*CI*PAY-1~"
        "SVC*HC:99213*100.00*80.00~CAS*PR*1*20.00~SE*8*0001~"
        "GE*1*1~IEA*1*000000001~"
    ).encode()


X12 = _valid_835_bytes()


def _route_batch_fixture():
    artifact_id = uuid4()
    digest = "a" * 64
    artifact = SimpleNamespace(
        artifact_id=artifact_id,
        content_sha256=digest,
        model_dump=lambda **_kwargs: {"artifact_id": str(artifact_id), "content_sha256": digest},
    )
    return SimpleNamespace(
        provenance=SimpleNamespace(artifact=artifact),
        ingestion=SimpleNamespace(disposition="ACCEPTED"),
        validation=SimpleNamespace(model_dump=lambda **_kwargs: {"status": "VALID"}),
        transactions=(),
        batch_id=uuid4(),
    )


def test_batch_api_surfaces_pending_lineage_and_rejects_conflicts(monkeypatch):
    from backend.app.modules.provider_preidr.api import remittance as remittance_api

    monkeypatch.setattr(
        remittance_api,
        "run_a02_analysis_pipeline",
        lambda *_args, **_kwargs: pytest.fail("remittance ingestion must not execute A02"),
        raising=False,
    )

    monkeypatch.setattr(
        LocalProtectedArtifactStore,
        "from_environment",
        classmethod(lambda cls, **_kwargs: SimpleNamespace(exists=lambda _artifact: True)),
    )
    batch = _route_batch_fixture()

    class FakeDb:
        def __init__(self):
            self.rollbacks = 0
            self.commits = 0

        def get(self, _model, _artifact_id):
            return SimpleNamespace(content_sha256=batch.provenance.artifact.content_sha256)

        def commit(self):
            self.commits += 1

        def rollback(self):
            self.rollbacks += 1

    pending = {"status": "PENDING", "events": ["reversal"], "findings": [{"code": "PREDECESSOR_NOT_RECEIVED"}]}
    monkeypatch.setattr(
        remittance_api,
        "persist_validated_batch",
        lambda *_args, **_kwargs: SimpleNamespace(batch_id=batch.batch_id, correction_lineage=pending),
    )
    pending_db = FakeDb()
    response = create_remittance_batch(
        batch,
        sender_id=None,
        client=AuthenticatedClient("payer-client", frozenset({"remittance:ingest"})),
        db=pending_db,
    )
    assert response["correction_lineage"] == pending
    assert pending_db.commits == 1

    monkeypatch.setattr(
        remittance_api,
        "persist_validated_batch",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            CorrectionLineageConflict([{"code": "INVALID_REVERSAL_TRANSITION"}])
        ),
    )
    conflict_db = FakeDb()
    with pytest.raises(HTTPException) as error:
        create_remittance_batch(
            batch,
            sender_id=None,
            client=AuthenticatedClient("payer-client", frozenset({"remittance:ingest"})),
            db=conflict_db,
        )
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "CORRECTION_LINEAGE_CONFLICT"
    assert conflict_db.rollbacks == 1


def test_reconciliation_api_is_explicit_and_returns_persisted_derived_result(monkeypatch):
    from backend.app.modules.provider_preidr.api import remittance as remittance_api

    transaction_id = uuid4()
    payload = {
        "status": "BALANCED",
        "calculated_difference": "0.00",
        "evaluation": "DERIVED",
    }
    calls = []

    class FakeDb:
        def __init__(self):
            self.commits = 0
            self.rollbacks = 0

        def commit(self):
            self.commits += 1

        def rollback(self):
            self.rollbacks += 1

    monkeypatch.setattr(
        remittance_api,
        "persist_transaction_reconciliation",
        lambda db, *, transaction_id: (
            calls.append((db, transaction_id))
            or SimpleNamespace(evidence_payload=payload)
        ),
    )
    db = FakeDb()
    result = reconcile_persisted_transaction(
        transaction_id,
        client=AuthenticatedClient("reviewer-client", frozenset({"remittance:review"})),
        db=db,
    )
    assert result == payload
    assert calls == [(db, transaction_id)]
    assert db.commits == 1
    assert db.rollbacks == 0


def test_remittance_routes_are_registered():
    paths = app.openapi()["paths"]
    assert "post" in paths["/api/v1/provider-preidr/remittance-batches"]
    assert "get" in paths["/api/v1/provider-preidr/remittance-transactions/{transaction_id}"]
    assert "get" in paths["/api/v1/provider-preidr/remittance-batches/{batch_id}/unmatched-claims"]
    assert "post" in paths["/api/v1/provider-preidr/remittance-adjudications/{record_id}/match"]


def test_transaction_evidence_retrieval_returns_persisted_rows_without_storage_paths(monkeypatch):
    transaction_id = uuid4()
    batch_id = uuid4()
    transaction = SimpleNamespace(
        transaction_id=transaction_id,
        batch_id=batch_id,
        transaction_control_number="0001",
        evidence_payload={"payment_amount": "12.00"},
    )
    adjudication = SimpleNamespace(
        adjudication_id="claim-1", evidence_payload={"payer_paid_amount": "12.00"}
    )

    class Result:
        def all(self):
            return [adjudication]

    class FakeDb:
        def get(self, _model, requested_id):
            return transaction if requested_id == transaction_id else None

        def scalars(self, _query):
            return Result()

    monkeypatch.setenv("REMITTANCE_API_TOKEN", "read-secret")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "read-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:read")
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: FakeDb()
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v1/provider-preidr/remittance-transactions/{transaction_id}",
                headers={"Authorization": "Bearer read-secret"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["batch_id"] == str(batch_id)
        assert body["evidence"] == transaction.evidence_payload
        assert body["adjudications"] == [{
            "adjudication_id": "claim-1",
            "evidence": adjudication.evidence_payload,
        }]
        assert "storage_key" not in response.text and "path" not in response.text
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


@pytest.mark.parametrize(
    "token,scopes,expected_status",
    [(None, "remittance:review", 401), ("wrong", "remittance:review", 401),
     ("review-secret", "remittance:read", 403)],
)
def test_explicit_reconciliation_requires_authenticated_review_scope(
    monkeypatch, token, scopes, expected_status
):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "review-secret")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "review-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", scopes)
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: None
    try:
        headers = {"X-Remittance-Scopes": "remittance:review"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/provider-preidr/remittance-transactions/{uuid4()}/reconcile",
                headers=headers,
            )
        assert response.status_code == expected_status
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


def test_remittance_api_fails_closed_without_token_configuration(monkeypatch):
    monkeypatch.delenv("REMITTANCE_API_TOKEN", raising=False)
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "test-client")
    with pytest.raises(HTTPException) as error:
        require_remittance_token("Bearer unused")
    assert error.value.status_code == 503


def test_remittance_api_rejects_invalid_bearer_token(monkeypatch):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "expected-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "test-client")
    with pytest.raises(HTTPException) as error:
        require_remittance_token("Bearer wrong-token")
    assert error.value.status_code == 401


def test_remittance_api_accepts_configured_bearer_token(monkeypatch):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "expected-token")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "test-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:read,remittance:ingest")
    principal = require_remittance_token("Bearer expected-token")
    assert principal.client_id == "test-client"
    assert "remittance:ingest" in principal.scopes


@pytest.mark.parametrize(
    "authorization,scopes,expected_status",
    [(None, "remittance:ingest", 401), ("Bearer invalid", "remittance:ingest", 401),
     ("Bearer trusted", "remittance:read", 403)],
)
def test_batch_ingestion_requires_server_configured_ingest_scope(
    monkeypatch, authorization, scopes, expected_status
):
    from tests.unit.provider_preidr.test_remittance_persistence import batch_fixture

    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "ingest-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", scopes)
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: None
    try:
        headers = {"X-Remittance-Scopes": "remittance:ingest"}
        if authorization is not None:
            headers["Authorization"] = authorization
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/provider-preidr/remittance-batches",
                json=batch_fixture().model_dump(mode="json"),
                headers=headers,
            )
        assert response.status_code == expected_status
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


def test_artifact_upload_and_retrieval_are_scoped_and_deduplicate_bytes(monkeypatch):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted-test-secret")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "server-configured-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:ingest,remittance:review")
    authorization_calls = []

    class FakeStore:
        max_file_bytes = 2048

        def store(self, content, *, filename, content_type=None):
            digest = hashlib.sha256(content).hexdigest()
            artifact_id = UUID(digest[:32])
            return ProtectedArtifactRef(
                artifact_id=artifact_id,
                storage_key=f"{digest[:2]}/{digest}.x12",
                content_sha256=digest,
                access_policy_id="test-access",
                retention_policy_id="test-retention",
            )

        def read(self, artifact, *, actor_id):
            authorization_calls.append((actor_id, artifact.artifact_id))
            assert actor_id == "server-configured-client"
            return X12

    monkeypatch.setattr(
        LocalProtectedArtifactStore,
        "from_environment",
        classmethod(lambda cls, **kwargs: FakeStore()),
    )

    class FakeDb:
        def __init__(self):
            self.artifact = None

        def scalar(self, _statement):
            return self.artifact

        def add(self, row):
            self.artifact = row

        def commit(self):
            pass

        def get(self, _model, artifact_id):
            if self.artifact and self.artifact.artifact_id == artifact_id:
                return self.artifact
            return None

    db = FakeDb()
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            headers = {
                "Authorization": "Bearer trusted-test-secret",
                "X-Artifact-Filename": "upload.835",
                "X-Remittance-Client-ID": "forged-client",
                "X-Remittance-Scopes": "remittance:review,remittance:admin",
            }
            first = client.post("/api/v1/provider-preidr/remittance-artifacts", content=X12, headers=headers)
            second = client.post("/api/v1/provider-preidr/remittance-artifacts", content=X12, headers=headers)
            assert first.status_code == second.status_code == 201
            first_body, second_body = first.json(), second.json()
            assert first_body["artifact_id"] == second_body["artifact_id"]
            assert first_body["content_sha256"] == second_body["content_sha256"]
            assert first_body["semantic_mapping_status"] == second_body["semantic_mapping_status"]
            assert first_body["projection_summary"] == second_body["projection_summary"]
            assert first_body["structural_status"] == "VALID"
            assert first_body["semantic_mapping_status"] == "UNVERIFIED_PROJECTED"
            assert first_body["transaction_count"] == 1
            assert first_body["projection_summary"] == {
                "claim_occurrences": 1,
                "service_line_candidates": 1,
                "adjustments": 1,
                "provider_adjustment_segments": 0,
                "mapping_status": "UNVERIFIED",
            }
            assert "storage_key" not in first_body and "path" not in first_body
            assert db.artifact.uploaded_by_client_id == "server-configured-client"

            artifact_id = first_body["artifact_id"]
            retrieved = client.get(
                f"/api/v1/provider-preidr/remittance-artifacts/{artifact_id}",
                headers={
                    "Authorization": "Bearer trusted-test-secret",
                    "X-Remittance-Client-ID": "forged-client",
                    "X-Remittance-Scopes": "remittance:review",
                },
            )
            assert retrieved.status_code == 200
            assert retrieved.content == X12
            assert retrieved.headers["cache-control"] == "no-store"
            assert retrieved.headers["x-content-type-options"] == "nosniff"

            projection = client.get(
                f"/api/v1/provider-preidr/remittance-artifacts/{artifact_id}/projection",
                headers={"Authorization": "Bearer trusted-test-secret"},
            )
            assert projection.status_code == 200
            projection_body = projection.json()
            assert projection_body["authoritative_evidence_created"] is False
            assert projection_body["semantic_mapping_status"] == "UNVERIFIED_PROJECTED"
            raw_claim = projection_body["transactions"][0]["claims"][0]
            assert raw_claim["payer_claim_control_number"] == "PAY-1"
            assert raw_claim["service_lines"][0]["source_segments"][0]["segment_ordinal"] == 8
            assert raw_claim["service_lines"][0]["source_segments"][1]["segment_ordinal"] == 9
            assert raw_claim["service_lines"][0]["adjustments"][0]["group_code"] == "PR"
            assert projection_body["transactions"][0]["transaction_segments"][0]["segment_id"] == "ST"
            assert projection_body["identity_resolution"][0]["status"] == "REVIEW_REQUIRED"
            assert projection_body["transactions"][0]["party_candidates"][0]["role_candidate"] == "PAYER"
            assert projection_body["transactions"][0]["party_candidates"][1]["role_candidate"] == "PAYEE"
            assert projection_body["identity_resolution"][1]["status"] == "REVIEW_REQUIRED"
            assert projection_body["claim_associations"][0]["status"] == "REVIEW_REQUIRED"
            assert projection_body["service_line_associations"][0]["status"] == "REVIEW_REQUIRED"
            assert projection.headers["cache-control"] == "no-store"
            assert authorization_calls == [
                ("server-configured-client", UUID(artifact_id)),
                ("server-configured-client", UUID(artifact_id)),
            ]
            monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "different-client")
            forbidden = client.get(
                f"/api/v1/provider-preidr/remittance-artifacts/{artifact_id}/projection",
                headers={"Authorization": "Bearer trusted-test-secret"},
            )
            assert forbidden.status_code == 403
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


@pytest.mark.parametrize(
    "method,path,scopes,kwargs",
    [
        ("post", "/api/v1/provider-preidr/remittance-artifacts", "remittance:read", {"content": X12, "headers": {"X-Artifact-Filename": "upload.x12", "X-Remittance-Scopes": "remittance:ingest"}}),
        ("get", f"/api/v1/provider-preidr/remittance-artifacts/{uuid4()}", "remittance:ingest", {"headers": {"X-Remittance-Scopes": "remittance:review"}}),
    ],
)
def test_artifact_endpoints_reject_clients_without_required_scope(
    monkeypatch, method, path, scopes, kwargs
):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted-test-secret")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "server-configured-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", scopes)
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: None
    try:
        with TestClient(app) as client:
            headers = {"Authorization": "Bearer trusted-test-secret", **kwargs.pop("headers", {})}
            response = getattr(client, method)(path, headers=headers, **kwargs)
        assert response.status_code == 403
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


@pytest.mark.parametrize(
    "authorization,expected_status",
    [(None, 401), ("Bearer wrong-secret", 401)],
)
def test_artifact_upload_rejects_missing_or_invalid_credentials(
    monkeypatch, authorization, expected_status
):
    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted-test-secret")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "server-configured-client")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:ingest")
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: None
    try:
        headers = {"X-Artifact-Filename": "upload.x12"}
        if authorization is not None:
            headers["Authorization"] = authorization
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/provider-preidr/remittance-artifacts",
                content=X12,
                headers=headers,
            )
        assert response.status_code == expected_status
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


def test_reviewer_impersonation_is_only_asserted_and_authenticated_client_is_recorded(
    monkeypatch,
):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from backend.app.modules.provider_preidr.api import remittance as remittance_api

    monkeypatch.setenv("REMITTANCE_API_TOKEN", "trusted-test-secret")
    monkeypatch.setenv("REMITTANCE_API_CLIENT_ID", "server-configured-review-service")
    monkeypatch.setenv("REMITTANCE_API_SCOPES", "remittance:review")
    record_id = uuid4()
    resolution_id = uuid4()
    match_id = uuid4()
    latest = SimpleNamespace(
        status="NEEDS_REVIEW",
        decision_payload={"result": {"match_id": str(match_id), "candidates": []}},
        ruleset_version="matching-v1",
    )

    class FakeDb:
        def get(self, _model, requested_id):
            return SimpleNamespace(record_id=record_id) if requested_id == record_id else None

        def scalar(self, _statement):
            return latest

        def commit(self):
            pass

    recorded = {}

    def append_resolution(_db, **kwargs):
        recorded["resolution"] = kwargs
        return SimpleNamespace(resolution_id=resolution_id)

    def append_decision(_db, **kwargs):
        recorded["decision"] = kwargs

    monkeypatch.setattr(remittance_api, "append_reviewer_resolution", append_resolution)
    monkeypatch.setattr(remittance_api, "append_match_decision", append_decision)
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = lambda: FakeDb()
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/provider-preidr/remittance-adjudications/{record_id}/match-resolution",
                headers={
                    "Authorization": "Bearer trusted-test-secret",
                    "X-Reviewer-ID": "victim-reviewer",
                },
                json={
                    "resolution_id": str(resolution_id),
                    "match_id": str(match_id),
                    "decision": "REJECT",
                    "selected_target": None,
                    "reviewer_id": "victim-reviewer",
                    "resolved_at": datetime.now(timezone.utc).isoformat(),
                    "reason": "Impersonation attempt test",
                },
            )
        assert response.status_code == 200
        saved = recorded["resolution"]
        assert saved["authenticated_client_id"] == "server-configured-review-service"
        assert saved["asserted_reviewer_id"] == "victim-reviewer"
        assert saved["payload"]["reviewer_identity_verified"] is False
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


@pytest.mark.parametrize(
    "filename,content",
    [("../outside.x12", X12), ("upload.x12", b"not X12")],
)
def test_artifact_upload_rejects_path_injection_and_invalid_bytes(
    monkeypatch, tmp_path, filename, content
):
    monkeypatch.setenv("REMITTANCE_ARTIFACT_ROOT", str(tmp_path / "private"))
    prior_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[require_remittance_token] = lambda: AuthenticatedClient(
        "ingest-client", frozenset({"remittance:ingest"})
    )
    app.dependency_overrides[get_db] = lambda: None
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/provider-preidr/remittance-artifacts",
                content=content,
                headers={"X-Artifact-Filename": filename},
            )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior_overrides)


def test_artifact_validation_rejects_both_path_separators_empty_and_unsupported_inputs():
    store = LocalProtectedArtifactStore(Path.cwd() / "unused-step5-artifact-root")
    invalid_inputs = [
        ("../outside.x12", X12, "application/edi-x12"),
        (r"..\outside.x12", X12, "application/edi-x12"),
        ("empty.835", b"", "application/edi-x12"),
        ("unsupported.pdf", X12, "application/edi-x12"),
        ("bad-content-type.x12", X12, "application/pdf"),
        ("bad-signature.x12", b"not X12", "application/edi-x12"),
    ]
    for filename, content, content_type in invalid_inputs:
        with pytest.raises(ValueError):
            store.store(content, filename=filename, content_type=content_type)
    small_limit_store = LocalProtectedArtifactStore(
        Path.cwd() / "unused-step5-small-limit-root", max_file_bytes=2
    )
    with pytest.raises(ValueError, match="maximum size"):
        small_limit_store.store(b"ISA", filename="too-large.x12")


def test_artifact_integrity_failure_response_does_not_expose_storage_path(monkeypatch):
    from backend.app.modules.provider_preidr.api.remittance import retrieve_remittance_artifact

    artifact_id = uuid4()
    digest = "a" * 64
    row = SimpleNamespace(
        artifact_id=artifact_id,
        storage_key=f"{digest[:2]}/{digest}.x12",
        content_sha256=digest,
        access_policy_id="restricted",
        retention_policy_id="retention-v1",
    )

    class FakeDb:
        def get(self, _model, key):
            return row if key == artifact_id else None

    class BrokenStore:
        def read(self, _artifact, *, actor_id):
            raise RuntimeError("integrity failed at C:\\private\\remittance\\artifact.x12")

    monkeypatch.setattr(
        LocalProtectedArtifactStore,
        "from_environment",
        classmethod(lambda cls, **_kwargs: BrokenStore()),
    )
    with pytest.raises(HTTPException) as error:
        retrieve_remittance_artifact(
            artifact_id,
            client=AuthenticatedClient("review-client", frozenset({"remittance:review"})),
            db=FakeDb(),
        )
    assert error.value.status_code == 503
    assert "C:\\private" not in str(error.value.detail)
