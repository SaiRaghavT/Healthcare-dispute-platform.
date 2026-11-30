"""No database/network writes: verify the dispute-independent architecture."""
from contextlib import nullcontext
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4
import importlib
from io import StringIO

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from backend.app.main import app
from backend.app.core.database import get_db
from backend.app.core.human_auth import get_current_principal
from backend.app.modules.provider_preidr.models import CanonicalClaim, CanonicalClaimAnalysis, ClaimIntake
from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service as service
from backend.app.modules.provider_preidr.api import canonical_claims as api
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import normalize_fhir_claim
from backend.app.modules.provider_preidr.schemas.api import NormalizedClaimResponse
from backend.app.modules.provider_preidr.schemas.validation import BusinessValidationResult, DuplicateDetectionResult, ResolvedClaimReferences
from tests.unit.provider_preidr.test_a01_intake_normalization import _base_fhir_claim


@pytest.fixture
def context(monkeypatch):
    provider, user = uuid4(), uuid4()
    payload = _base_fhir_claim(total={"value": "250.00", "currency": "USD"},
                               line_net={"value": "250.00", "currency": "USD"},
                               location={"coding": [{"code": "11"}]})
    normalized = normalize_fhir_claim(payload, "HOSPITAL_EHR")
    business = BusinessValidationResult(is_valid=True)
    references = ResolvedClaimReferences(is_valid=True, patient_id=uuid4(), payer_organization_id=uuid4(),
                                         provider_organization_id=provider)
    monkeypatch.setattr(service, "_validate", lambda *args: (normalized, business, references))
    monkeypatch.setattr(service, "_evaluate_saved_intake", lambda db, receipt, _: ({
        "intake_id": receipt.intake_id, "intake_status": receipt.intake_status,
        "validation_profile": "legacy-compatible", "validation_status": "PENDING_REVIEW",
        "business_validation": business, "reference_validation": references,
        "duplicate_detection": DuplicateDetectionResult(is_duplicate=False),
        "normalized_claim": NormalizedClaimResponse.model_validate(normalized.model_dump(exclude={"raw_source"})),
    }, normalized))
    db = MagicMock()
    db.scalars.return_value.all.return_value = []
    db.execute.return_value.fetchall.return_value = []
    db.begin_nested.side_effect = lambda: nullcontext()
    added = []

    def add(row):
        if isinstance(row, ClaimIntake) and row.intake_id is None:
            row.intake_id = uuid4()
        added.append(row)

    db.add.side_effect = add
    return SimpleNamespace(provider=provider, user=user, payload=payload, normalized=normalized,
                           business=business, references=references, db=db, added=added)


def test_provider_submission_stages_in_one_commit_without_registration_or_dispute(context):
    c = context
    intake = service.import_external_claim(c.db, provider_id=c.provider, user_id=c.user,
                                           source_system="HOSPITAL_EHR", payload=c.payload)
    assert any(isinstance(row, CanonicalClaim) for row in c.added)
    assert intake.intake_status == "APPROVED"
    assert intake.linked_dispute_id is None
    assert not any(isinstance(row, CanonicalClaimAnalysis) for row in c.added)
    assert c.db.commit.call_count == 1
    audits = [row for row in c.added if hasattr(row, "event_type")]
    assert [row.event_type for row in audits] == ["A01_CLAIM_IMPORTED", "A01_CLAIM_REGISTERED"]


def test_standalone_submission_and_import_share_exact_replay_and_registration(tmp_path, monkeypatch):
    from uuid import UUID
    from backend.app.a01 import app as a01
    from backend.app.modules.provider_preidr.agents.a01_claim_intake import r4_policy
    from backend.app.modules.provider_preidr.services.A01_claim_intake import a01_deployment
    from tests.unit.provider_preidr.test_a01_fhir_r4 import fixture
    from tests.unit.provider_preidr.test_a01_release_fixes import deployment_document

    config, user_id = deployment_document()
    connector = config["connectors"][0]
    provider_id = UUID(connector["provider_organization_id"])
    source = connector["source_system"]
    path = tmp_path / "trusted-sources.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("PROVIDER_PREIDR_A01_CONFIG", str(path))
    for key in ("_directories", "_loaded_path"):
        monkeypatch.setattr(a01_deployment, key, {} if key == "_directories" else None)
    for key in ("CONNECTOR_POLICIES", "AUTHORIZED_IMPORT_SOURCES"):
        isolated = {}
        monkeypatch.setattr(a01_deployment, key, isolated)
        monkeypatch.setattr(r4_policy, key, isolated)
    db = MagicMock()
    db.begin_nested.side_effect = nullcontext
    records = {}
    def capture(row):
        if isinstance(row, ClaimIntake):
            row.intake_id = uuid4()
            records["intake"] = row
        if isinstance(row, CanonicalClaim):
            records["canonical"] = row
    db.add.side_effect = capture
    db.scalars.return_value.all.side_effect = lambda: [records["intake"]] if "intake" in records else []
    db.scalar.side_effect = lambda statement: records["canonical"].canonical_claim_id
    monkeypatch.setitem(a01.dependency_overrides, get_db, lambda: db)
    monkeypatch.setitem(a01.dependency_overrides, get_current_principal,
                        lambda: SimpleNamespace(user_id=user_id, permissions={"claim:import"}))
    monkeypatch.setattr(api, "organization_membership_allows_claim_approval", lambda *args, **kwargs: True)
    monkeypatch.setattr(api, "require_storage", lambda db: None)
    body = ("\n" + r4_policy.lossless_json({"source_system": source, "claim": fixture()}) + "\n").encode()
    prefix = f"/api/v1/provider-preidr/organizations/{provider_id}"
    with TestClient(a01) as client:
        first = client.post(prefix + "/claim-imports", content=body, headers={"Content-Type": "application/json"})
        replay = client.post(prefix + "/claim-submissions", params={"source_system": source}, content=body)
        denied = client.post(f"/api/v1/provider-preidr/organizations/{uuid4()}/claim-submissions",
                             params={"source_system": source}, content=body)
        routes = a01.openapi()["paths"]
    assert first.status_code == 201, first.text
    assert replay.status_code == 201 and replay.json() == first.json()
    assert first.json()["intake_status"] == "APPROVED"
    assert "registration_required" not in first.json()
    assert first.json()["canonical_claim_id"] is not None
    assert "canonical" in records
    assert denied.status_code == 403
    assert db.commit.call_count == 1
    proof = records["intake"].validation_result["_a01_source"]
    assert proof["original_request"].encode() == body
    assert proof["original_request_sha256"] == hashlib.sha256(body).hexdigest()
    assert all(not route.endswith(("/analysis", "/underpayment", "/dispute-link", "/remittance-associations")) for route in routes)


def test_import_and_register_without_dispute_awaits_accepted_remittance(context):
    c = context
    intake = service.import_external_claim(c.db, provider_id=c.provider, user_id=c.user,
                                           source_system="HOSPITAL_EHR", payload=c.payload)
    assert intake.intake_status == "APPROVED"
    assert intake.linked_dispute_id is None and intake.target_dispute_id is None
    assert c.db.commit.call_count == 1  # receipt, canonical claim, and audits share the commit
    claim = next(row for row in c.added if isinstance(row, CanonicalClaim))
    assert claim.normalized_claim["lines"][0]["source_net_amount"] == "250.00"
    assert "dispute_id" not in claim.__table__.columns
    c.db.scalar.side_effect = [claim]
    original = deepcopy(claim.normalized_claim)
    with pytest.raises(service.RemittanceRequired):
        service.analyze_registered_claim(c.db, canonical_claim_id=claim.canonical_claim_id,
                                         provider_id=c.provider, user_id=c.user)
    assert claim.normalized_claim == original
    assert not any(isinstance(row, CanonicalClaimAnalysis) for row in c.added)
    assert [row.event_type for row in c.added if hasattr(row, "event_type")] == [
        "A01_CLAIM_IMPORTED", "A01_CLAIM_REGISTERED"]


def test_rejected_receipt_cannot_be_reprocessed(context):
    c = context
    intake = ClaimIntake(intake_id=uuid4(), provider_organization_id=c.provider,
                         intake_status="REJECTED", raw_source=c.payload)
    c.db.scalar.return_value = intake
    with pytest.raises(service.RegistrationConflict):
        service.validate_and_save_intake(c.db, intake_id=intake.intake_id,
                                         provider_id=c.provider, user_id=c.user)
    assert not any(isinstance(row, CanonicalClaim) for row in c.added)
    c.db.rollback.assert_called_once()


def test_duplicate_review_is_tenant_scoped_and_preserves_the_receipt(context):
    c = context
    c.db.scalars.return_value.all.return_value = [ClaimIntake(
        intake_id=uuid4(), source_system="HOSPITAL_EHR", raw_source=c.payload)]
    intake = service.import_external_claim(c.db, provider_id=c.provider, user_id=c.user,
                                           source_system="HOSPITAL_EHR", payload=c.payload)
    assert intake.intake_status == "DUPLICATE_REVIEW"
    assert intake.duplicate_result["is_duplicate"]
    assert not any(isinstance(row, CanonicalClaim) for row in c.added)
    assert "provider_organization_id" in str(c.db.scalars.call_args.args[0])


def test_processing_replay_never_creates_a_second_canonical_record(context):
    c = context
    intake = ClaimIntake(intake_id=uuid4(), provider_organization_id=c.provider,
                         intake_status="APPROVED", raw_source=c.payload,
                         source_system="HOSPITAL_EHR", source_claim_id=c.normalized.source_claim_id)
    c.db.scalars.return_value.all.return_value = [intake]
    assert service.import_external_claim(c.db, provider_id=c.provider, user_id=c.user,
                                         source_system="HOSPITAL_EHR", payload=c.payload) is intake
    c.db.add.assert_not_called()


def test_view_only_caller_cannot_record_review(monkeypatch):
    db = MagicMock()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    monkeypatch.setitem(app.dependency_overrides, get_current_principal,
                        lambda: SimpleNamespace(user_id=uuid4(), permissions={"claim:view"}))
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/provider-preidr/organizations/{uuid4()}/claim-intakes/{uuid4()}/validation",
        )
    assert response.status_code == 403
    db.add.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize("path", ["/claims/intake", "/organizations/{provider}/claim-imports"])
def test_all_external_import_entry_points_require_authentication(path):
    original = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/provider-preidr" + path.format(provider=uuid4()), json={})
        assert response.status_code == 401
    finally:
        app.dependency_overrides.update(original)


def test_cross_tenant_import_is_rejected_before_storage_access(monkeypatch):
    db = MagicMock()
    principal = SimpleNamespace(user_id=uuid4(), permissions={"claim:import"})
    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: principal
    monkeypatch.setattr(api, "organization_membership_allows_claim_approval", lambda *args, **kwargs: False)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/v1/provider-preidr/organizations/{uuid4()}/claim-imports",
                                   json={"source_system": "EHR", "claim": _base_fhir_claim()})
        assert response.status_code == 404
        db.execute.assert_not_called()
        db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_view_only_principal_cannot_register_or_execute_analysis():
    db = MagicMock()
    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(user_id=uuid4(), permissions={"claim:view"})
    prefix = f"/api/v1/provider-preidr/organizations/{uuid4()}"
    try:
        with TestClient(app) as client:
            assert client.post(f"{prefix}/claim-intakes/{uuid4()}/registration", json={}).status_code == 404
            assert client.post(f"{prefix}/canonical-claims/{uuid4()}/analysis").status_code == 403
        db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_source_provider_cannot_spoof_the_authorized_tenant(monkeypatch):
    monkeypatch.setattr(service, "build_reference_directory", lambda *args: object())
    monkeypatch.setattr(service, "validate_claim_references", lambda *args: SimpleNamespace(provider_organization_id=uuid4()))
    db = MagicMock()
    with pytest.raises(ValueError, match="authorized provider"):
        service._validate(db, _base_fhir_claim(), "EHR", uuid4())
    db.add.assert_not_called()


def test_audit_failure_rolls_back_import_instead_of_leaving_an_unaudited_receipt(context, monkeypatch):
    c = context
    monkeypatch.setattr(service, "record_business_audit_event", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("audit failed")))
    with pytest.raises(RuntimeError, match="audit failed"):
        service.import_external_claim(c.db, provider_id=c.provider, user_id=c.user,
                                      source_system="HOSPITAL_EHR", payload=c.payload)
    c.db.commit.assert_not_called()
    c.db.rollback.assert_called_once()


def test_a02_only_accepts_persisted_canonical_ids_and_refuses_payload_overrides(monkeypatch):
    db = MagicMock()
    principal = SimpleNamespace(user_id=uuid4(), permissions={"analysis:execute"})
    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: principal
    monkeypatch.setattr(api, "authorize", lambda *args: None)
    monkeypatch.setattr(api, "require_storage", lambda *args: None)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/v1/provider-preidr/organizations/{uuid4()}/canonical-claims/{uuid4()}/analysis",
                                   json={"billed_amount": "1.00", "claim": {"id": "external"}})
        assert response.status_code == 422
        db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_missing_migration_returns_503_without_legacy_fallback():
    db = MagicMock()
    db.execute.return_value.one.return_value = (None, None)
    with pytest.raises(Exception) as error:
        api.require_storage(db)
    assert error.value.status_code == 503
    db.add.assert_not_called()


def test_migration_is_additive_and_has_no_dispute_fk_or_backfill(monkeypatch):
    migration = importlib.import_module("backend.migrations.versions.20261117_0012_independent_canonical_claims")
    operations = MagicMock()
    monkeypatch.setattr(migration, "op", operations)
    migration.upgrade()  # recording operations only; no database or DDL execution
    assert [call.args[0] for call in operations.create_table.call_args_list] == ["canonical_claim", "canonical_claim_analysis"]
    for cls in (CanonicalClaim, CanonicalClaimAnalysis):
        ddl = str(CreateTable(cls.__table__).compile(dialect=postgresql.dialect()))
        assert "dispute_case" not in ddl and "dispute_claim" not in ddl
    sql = "\n".join(str(call.args[0]) for call in operations.execute.call_args_list)
    assert "TRUNCATE" in sql and "BEFORE UPDATE OR DELETE" in sql
    assert "DELETE FROM" not in sql and "UPDATE public." not in sql
    with pytest.raises(RuntimeError, match="archival"):
        migration.downgrade()


def test_migration_compiles_offline_for_postgresql_without_a_connection(monkeypatch):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = importlib.import_module("backend.migrations.versions.20261117_0012_independent_canonical_claims")
    output = StringIO()
    context = MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output})
    monkeypatch.setattr(migration, "op", Operations(context))
    migration.upgrade()  # renders SQL into memory; no engine or connection
    sql = output.getvalue()
    assert "CREATE TABLE public.canonical_claim (" in sql
    assert "CREATE TABLE public.canonical_claim_analysis (" in sql
    assert "REFERENCES public.claim_intake (intake_id, provider_organization_id)" in sql
    assert "claim:import" in sql and "rp.revoked_at IS NULL" in sql
    assert "INSERT INTO public.canonical_claim" not in sql
    assert "ALTER TABLE public.dispute" not in sql
    assert "BEFORE UPDATE OR DELETE" in sql and "BEFORE TRUNCATE" in sql
