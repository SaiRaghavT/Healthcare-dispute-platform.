"""Database-free quarantine and source-hardening migration verification."""
import base64
from io import StringIO
import importlib
import json
from uuid import uuid4
from unittest.mock import MagicMock
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.services.A01_claim_intake.a01_quarantine import RejectedSubmissionStore
from backend.app.modules.provider_preidr.services.remittance.protected_artifact_store import LocalProtectedArtifactStore


def test_quarantine_restricts_storage_before_writing_original_bytes(tmp_path, monkeypatch):
    phases = []
    monkeypatch.setattr(LocalProtectedArtifactStore, "_secure_directory", lambda p: phases.append("directory"))
    def secure(p):
        assert p.read_bytes() == b""
        phases.append("file")
    monkeypatch.setattr(LocalProtectedArtifactStore, "_secure_file", secure)
    body = b'{"SYNTHETIC":true,"claim":{"item":[{"sequence":false}]}}'
    store = RejectedSubmissionStore(tmp_path / "private", 7)
    # These tests mock the ACL helpers. Pre-create the directory so Python's
    # Windows ACL handling for mkdir(0o700) does not obscure those assertions.
    store.root.mkdir()
    identifier = store.store(body, provider_id=uuid4(), principal_id=uuid4(), source_system="SYNTHETIC")
    record = json.loads((store.root / f"{identifier}.quarantine").read_text())
    assert base64.b64decode(record["body_base64"]) == body
    assert record["expires_at"] > record["received_at"]
    assert phases == ["directory", "file"]


def test_quarantine_failure_writes_no_patient_content(tmp_path, monkeypatch):
    monkeypatch.setattr(LocalProtectedArtifactStore, "_secure_directory", lambda p: None)
    def denied(p): raise PermissionError("synthetic ACL failure")
    monkeypatch.setattr(LocalProtectedArtifactStore, "_secure_file", denied)
    store = RejectedSubmissionStore(tmp_path / "private", 7)
    store.root.mkdir()
    with pytest.raises(PermissionError): store.store(b'SYNTHETIC', provider_id=uuid4(), principal_id=uuid4(), source_system="SYNTHETIC")
    assert all(p.stat().st_size == 0 for p in store.root.iterdir())


def test_migration_0013_compiles_without_database(monkeypatch):
    revision = importlib.import_module("backend.migrations.versions.20261117_0013_a01_source_evidence")
    buffer = StringIO()
    monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer})))
    revision.upgrade()
    sql = buffer.getvalue()
    assert "BEFORE UPDATE OR DELETE" in sql and "BEFORE TRUNCATE" in sql
    assert "IS DISTINCT FROM" in sql and "_a01_source" in sql
    assert "CREATE INDEX" not in sql and "DELETE FROM" not in sql
    assert revision.down_revision == "20261117_0012"


def test_canonical_audit_migration_preserves_existing_resource_types(monkeypatch):
    revision = importlib.import_module("backend.migrations.versions.20261117_0014_a01_canonical_audit_resource")
    output = StringIO()
    monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output})))
    revision.upgrade()
    sql = output.getvalue()
    for kind in ("CANONICAL_CLAIM", "STAGED_CLAIM", "DISPUTE_CLAIM", "ANALYSIS", "UNDERPAYMENT_ASSESSMENT"):
        assert kind in sql
    assert "DELETE FROM" not in sql and revision.down_revision == "20261117_0013"


def test_revision_migration_compiles_and_preserves_history(monkeypatch):
    revision = importlib.import_module("backend.migrations.versions.20261117_0015_canonical_resource_revisions")
    output = StringIO()
    monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output})))
    revision.upgrade()
    sql = output.getvalue()
    assert "GENERATED ALWAYS" in sql and "UNIQUE NULLS NOT DISTINCT" in sql
    assert "trg_validate_canonical_revision" in sql
    assert "DELETE FROM" not in sql and "UPDATE public.canonical_claim" not in sql
    with pytest.raises(RuntimeError, match="archival"):
        revision.downgrade()


def test_invalid_submission_is_quarantined_after_authorization(monkeypatch):
    from backend.app.main import app
    from backend.app.core.database import get_db
    from backend.app.core.human_auth import get_current_principal
    from backend.app.modules.provider_preidr.api import canonical_claims as api
    original = dict(app.dependency_overrides)
    db = MagicMock(); captured = {}
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(user_id=uuid4(), permissions={"claim:import"})
    monkeypatch.setattr(api, "authorize", lambda *args: None)
    monkeypatch.setattr(api, "source_is_authorized", lambda *args: True)
    def store(body, **kwargs): captured.update(body=body, **kwargs); return uuid4()
    monkeypatch.setattr(RejectedSubmissionStore, "configured", lambda: SimpleNamespace(store=store))
    body = b'{"source_system":"SYNTHETIC","claim":{"resourceType":"Claim","id":"SYNTHETIC","item":[{"sequence":false}]}}'
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/v1/provider-preidr/organizations/{uuid4()}/claim-submissions?source_system=SYNTHETIC", content=body)
        assert response.status_code == 422
        assert captured["body"] == body
        assert "quarantine_id" in response.json()["detail"]
        db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear(); app.dependency_overrides.update(original)


def test_explicit_revision_appends_without_mutating_previous(monkeypatch):
    from copy import deepcopy
    from tests.unit.provider_preidr.test_a01_fhir_r4 import fixture, normalize, trusted_directory, SOURCE
    from backend.app.modules.provider_preidr.models import CanonicalClaim, ClaimIntake
    from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service as service
    payload = fixture(); payload["meta"]["versionId"] = "synthetic-vB"
    claim = normalize(payload); directory = trusted_directory(claim)
    previous_id = uuid4()
    previous = CanonicalClaim(canonical_claim_id=previous_id, registration_version=1,
        resource_version="synthetic-vA", normalized_claim={"untouched": True})
    before = deepcopy(previous.normalized_claim)
    intake = ClaimIntake(intake_id=uuid4(), intake_status="DUPLICATE_REVIEW", raw_source=payload,
        source_system=SOURCE, source_claim_id=payload["id"], provider_organization_id=directory.provider_organization_id)
    db = MagicMock(); db.scalar.side_effect = [intake, previous]
    monkeypatch.setattr(service, "build_reference_directory", lambda *args: directory)
    from backend.app.modules.provider_preidr.schemas.validation import DuplicateDetectionResult, DuplicateCandidate
    monkeypatch.setattr(service, "_duplicates", lambda *args, **kwargs: DuplicateDetectionResult(is_duplicate=True,
        candidates=[DuplicateCandidate(match_type="RESOURCE_REVISION", existing_claim_id=payload["id"],
                                       confidence="HIGH", reasons=["Source resource revision"])]))
    service.resolve_duplicate_review(db, intake_id=intake.intake_id,
        provider_id=directory.provider_organization_id, user_id=uuid4(), expected_previous_claim_id=previous_id,
        decision="ACCEPT_REVISION", reason="Reviewed source revision")
    result = next(call.args[0] for call in db.add.call_args_list if isinstance(call.args[0], CanonicalClaim))
    assert result.registration_version == 2 and result.supersedes_canonical_claim_id == previous_id
    assert previous.normalized_claim == before and previous.registration_version == 1
