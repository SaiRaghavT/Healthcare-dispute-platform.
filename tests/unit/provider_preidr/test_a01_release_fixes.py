"""Synthetic, database-free release blocker regressions."""
from copy import deepcopy
import json
from uuid import uuid4
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from tests.unit.provider_preidr.test_a01_fhir_r4 import fixture, normalize, trusted_directory, SOURCE
from backend.app.modules.provider_preidr.agents.a01_claim_intake import r4_policy as policy
from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import validate_claim_business_rules
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import validate_claim_references
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import build_reference_directory
from backend.app.modules.provider_preidr.services.A01_claim_intake import a01_deployment as deployment, canonical_claim_service as service
from backend.app.modules.provider_preidr.models import ClaimIntake


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch):
    monkeypatch.delenv("PROVIDER_PREIDR_A01_CONFIG", raising=False)
    old = [dict(mapping) for mapping in [policy.CONNECTOR_POLICIES, policy.AUTHORIZED_IMPORT_SOURCES, deployment._directories]]
    old_path = deployment._loaded_path
    yield
    for mapping, saved in zip([policy.CONNECTOR_POLICIES, policy.AUTHORIZED_IMPORT_SOURCES, deployment._directories], old):
        mapping.clear(); mapping.update(saved)
    deployment._loaded_path = old_path


@pytest.mark.parametrize("location", ["type", "priority", "product", "modifier"])
def test_caller_cannot_supply_internal_selection_state(location):
    payload = fixture()
    forged = {"coding": [{"system": "https://example.invalid/unsupported", "code": "UNTRUSTED"}],
        "selected": {"system": "https://example.invalid/unsupported", "code": "UNTRUSTED"}, "selection_status": "SELECTED"}
    if location in {"type", "priority"}: payload[location] = forged
    if location == "product": payload["item"][0]["productOrService"] = forged
    if location == "modifier": payload["item"][0]["modifier"] = [forged]
    claim = normalize(payload)
    assert validate_claim_business_rules(claim).errors
    assert claim.lines[0].service_code != "UNTRUSTED"
    assert payload.get(location) == forged if location in {"type", "priority"} else True


def test_supported_coding_cannot_be_replaced_by_forged_selection():
    payload = fixture()
    payload["item"][0]["productOrService"].update(selected={"system": "untrusted", "code": "FAKE"}, selection_status="SELECTED")
    result = normalize(payload)
    assert result.lines[0].service_code == "99213"
    assert result.raw_source == payload


@pytest.mark.parametrize("period", [{}, {"start": "not-a-date"}, {"start": "2026-02-30"},
    {"start": "2026-12-02", "end": "2026-12-01"}, {"start": None}, {"start": "2026-11-01T01:00:00"},
    {"start": "2026-12", "end": "2026-11"}])
def test_invalid_service_period_rejected(period):
    payload = fixture(); payload["item"][0].pop("servicedDate"); payload["item"][0]["servicedPeriod"] = period
    with pytest.raises(ValidationError): normalize(payload)


def test_valid_service_period_preserves_precision_without_fabricating_a_date():
    payload = fixture(); payload["item"][0].pop("servicedDate")
    payload["item"][0]["servicedPeriod"] = {"start": "2026-10", "end": "2026-11"}
    result = normalize(payload)
    assert result.lines[0].service_period == payload["item"][0]["servicedPeriod"]
    assert result.lines[0].service_date is None


def deployment_document():
    patient, provider, payer, principal = uuid4(), uuid4(), uuid4(), uuid4()
    refs = [
        {"reference": "Patient/SYNTH-PATIENT-001", "internal_id": str(patient), "is_active": True},
        {"reference": "Organization/SYNTH-PROVIDER-001", "internal_id": str(provider), "organization_type": "PROVIDER", "is_active": True},
        {"reference": "Organization/SYNTH-PAYER-001", "internal_id": str(payer), "organization_type": "PAYER", "is_active": True},
    ]
    for reference in ["Coverage/SYNTH-COVERAGE-001", "DocumentReference/SYNTH-DOCUMENT-001"]:
        refs.append({"reference": reference, "internal_id": str(uuid4()), "patient_id": str(patient),
            "payer_organization_id": str(payer), "is_active": True, "period_start": "2026-01-01", "period_end": "2026-12-31"})
    return {"connectors": [{"source_system": SOURCE, "provider_organization_id": str(provider),
        "principal_ids": [str(principal)], "source_base_url": "https://example.invalid/fhir",
        "identifier_systems": ["https://example.invalid/hospital/claim-number"],
        "service_systems": ["http://www.ama-assn.org/go/cpt"], "policy_version": "reviewed-v1", "references": refs}]}, principal


def test_process_configuration_wires_scoped_directory_without_database(tmp_path, monkeypatch):
    document, principal = deployment_document()
    path = tmp_path / "synthetic-a01.json"; path.write_text(json.dumps(document))
    monkeypatch.setenv("PROVIDER_PREIDR_A01_CONFIG", str(path))
    assert policy.source_is_authorized(principal, SOURCE)
    db = MagicMock()
    claim = normalize(fixture()); directory = build_reference_directory(db, claim)
    assert validate_claim_references(claim, directory).is_valid
    assert claim.provenance.policy_version == "reviewed-v1"
    db.execute.assert_not_called()
    db.connect.assert_not_called()
    assert not policy.source_is_authorized(uuid4(), SOURCE)


def test_unconfigured_strict_directory_does_not_query_global_tables():
    db = MagicMock(); directory = build_reference_directory(db, normalize(fixture()))
    assert not validate_claim_references(normalize(fixture()), directory).is_valid
    db.execute.assert_not_called()


def test_invalid_configuration_does_not_replace_valid_configuration(tmp_path):
    document, principal = deployment_document()
    path = tmp_path / "synthetic-a01.json"; path.write_text(json.dumps(document))
    deployment.load_configuration(path)
    saved = deepcopy(policy.AUTHORIZED_IMPORT_SOURCES)
    document["connectors"][0]["source_base_url"] = "https://example.invalid/fhir?untrusted=1"
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError): deployment.load_configuration(path)
    assert policy.AUTHORIZED_IMPORT_SOURCES == saved


def test_global_or_other_tenant_directory_is_rejected():
    claim = normalize(fixture()); directory = trusted_directory(claim)
    directory.provider_organization_id = uuid4()
    assert not validate_claim_references(claim, directory).is_valid


def test_identical_import_reuses_original_receipt(monkeypatch):
    payload = fixture(); normalized = normalize(payload)
    directory = trusted_directory(normalized)
    monkeypatch.setattr(service, "build_reference_directory", lambda *args: directory)
    proof = policy.capture_source_evidence(normalized, policy.lossless_json({"source_system": SOURCE, "claim": payload}).encode())
    previous = ClaimIntake(intake_id=uuid4(), source_system=SOURCE, source_claim_id=payload["id"], raw_source={},
        provider_organization_id=directory.provider_organization_id, validation_result={"_a01_source": proof}, intake_status="PENDING_REVIEW")
    db = MagicMock(); db.scalars.return_value.all.return_value = [previous]
    result = service.import_external_claim(db, provider_id=directory.provider_organization_id, user_id=uuid4(), source_system=SOURCE, payload=payload)
    assert result is previous
    db.add.assert_not_called()


def test_duplicate_review_receipt_does_not_poison_pending_original():
    payload = fixture(); normalized = normalize(payload)
    duplicate = ClaimIntake(source_system=SOURCE, intake_status="DUPLICATE_REVIEW", raw_source=payload)
    db = MagicMock(); db.scalars.return_value.all.return_value = [duplicate]
    assert not service._duplicates(db, normalized, uuid4()).is_duplicate


@pytest.mark.parametrize("decision,status", [("REJECT", "REJECTED"), ("RETURN_FOR_CORRECTION", "RETURNED_FOR_CORRECTION")])
def test_duplicate_review_records_explicit_decision(decision, status):
    provider, user, intake_id = uuid4(), uuid4(), uuid4()
    receipt = ClaimIntake(intake_id=intake_id, provider_organization_id=provider, intake_status="DUPLICATE_REVIEW", raw_source=fixture())
    db = MagicMock(); db.scalar.return_value = receipt
    result = service.resolve_duplicate_review(db, intake_id=intake_id, provider_id=provider, user_id=user,
        decision=decision, reason="Synthetic reviewer decision")
    assert result.intake_status == status
    assert result.validation_result["_a01_duplicate_review"]["reviewer_id"] == str(user)
    audit = db.add.call_args.args[0]
    assert audit.event_type == "A01_CLAIM_APPROVAL_DECIDED"
    assert audit.details["decision"] == status
    db.commit.assert_called_once()


def test_source_evidence_update_guard_allows_workflow_but_not_source_changes():
    from backend.app.modules.provider_preidr.models.claim_intake import validate_source_update
    original = {"validation_result": {"_a01_source": {"original_request": "synthetic"}},
        "raw_source": fixture(), "source_system": SOURCE, "source_claim_id": "synthetic", "provider_organization_id": uuid4()}
    workflow = deepcopy(original); workflow["validation_result"]["_a01_workflow"] = {"decision": "reviewed"}
    validate_source_update(original, workflow)
    for key in ("raw_source", "validation_result", "source_system", "source_claim_id", "provider_organization_id"):
        changed = deepcopy(original); changed[key] = None
        with pytest.raises(ValueError, match="immutable"): validate_source_update(original, changed)


def test_legacy_http_intake_preserves_original_request(monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.core.database import get_db
    from backend.app.core.human_auth import get_current_principal
    from backend.app.modules.provider_preidr.api import a01_claim_intake as api
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import normalize_fhir_claim
    original = dict(app.dependency_overrides)
    db = MagicMock(); captured = {}
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(user_id=uuid4(), permissions={"claim:import"})
    monkeypatch.setattr(api, "build_reference_directory", lambda **kwargs: object())
    monkeypatch.setattr(api, "_authorize_intake_provider", lambda *args: uuid4())
    monkeypatch.setattr("backend.app.modules.provider_preidr.api.canonical_storage.require_storage", lambda db: None)
    # Stop at the service boundary after inspecting capture, before any storage.
    def process(*args, **kwargs):
        captured.update(kwargs)
        raise ValueError("synthetic boundary")
    monkeypatch.setattr(service, "import_external_claim", process)
    body = policy.lossless_json({"source_system": SOURCE, "claim": fixture()}).encode()
    try:
        with TestClient(app) as client, pytest.raises(ValueError, match="synthetic boundary"):
            client.post("/api/v1/provider-preidr/claims/intake", content=body, headers={"Content-Type": "application/json"})
        assert captured["original_body"] == body
        assert captured["payload"] == policy.parse_original_request(body)["claim"]
        normalized = normalize_fhir_claim(captured["payload"], SOURCE)
        proof = policy.capture_source_evidence(normalized, captured["original_body"])
        assert proof["original_request"].encode() == body
        db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear(); app.dependency_overrides.update(original)


def test_policy_version_change_requires_renewed_review(monkeypatch):
    from dataclasses import replace
    payload = fixture(); claim = normalize(payload); directory = trusted_directory(claim)
    monkeypatch.setattr(service, "build_reference_directory", lambda *args: directory)
    proof = policy.capture_source_evidence(claim, policy.lossless_json({"source_system": SOURCE, "claim": payload}).encode())
    receipt = ClaimIntake(intake_id=uuid4(), source_system=SOURCE, source_claim_id=payload["id"],
        provider_organization_id=directory.provider_organization_id, intake_status="PENDING_REVIEW", raw_source=payload,
        validation_result={"_a01_source": proof})
    monkeypatch.setitem(policy.CONNECTOR_POLICIES, SOURCE, replace(policy.SelectionPolicy(), version="changed-policy"))
    db = MagicMock(); db.scalar.side_effect = [receipt, None]
    with pytest.raises(service.RegistrationConflict):
        service.validate_and_save_intake(db, intake_id=receipt.intake_id, provider_id=directory.provider_organization_id, user_id=uuid4())
    db.add.assert_not_called()
    db.rollback.assert_called_once()


def test_duplicate_serialization_rejects_stale_snapshot_isolation():
    db = MagicMock(); db.execute.return_value.scalar_one.return_value = "repeatable read"
    with pytest.raises(service.RegistrationConflict, match="READ COMMITTED"):
        service._lock_provider_intake(db, uuid4())
    assert db.execute.call_count == 1
