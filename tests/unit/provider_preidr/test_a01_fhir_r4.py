"""Pure A01 R4 regression tests. All resources and directories are synthetic."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import normalize_fhir_claim
from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import validate_claim_business_rules
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import validate_claim_references
from backend.app.modules.provider_preidr.agents.a01_claim_intake.duplicate_detector import detect_duplicate_candidates
from backend.app.modules.provider_preidr.agents.a01_claim_intake import r4_policy as policy
from backend.app.modules.provider_preidr.schemas.api import ClaimIntakeRequest, NormalizedClaimResponse
from backend.app.modules.provider_preidr.schemas.validation import ReferenceCandidate, ReferenceDirectory, RelatedResourceCandidate
from backend.app.modules.provider_preidr.models import CanonicalClaim, ClaimIntake
from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service as service

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/provider_preidr/a01_fhir_r4_synthetic"
SOURCE = "SYNTHETIC_HOSPITAL_EHR"


@pytest.fixture(autouse=True)
def selection_policy(monkeypatch):
    monkeypatch.setitem(policy.CONNECTOR_POLICIES, SOURCE, policy.SelectionPolicy(
        identifier_systems=("https://example.invalid/hospital/claim-number", "https://example.invalid/secondary/claim-number"),
        declared_fhir_release="4.0.1"))


def fixture(number=1):
    path = next(FIXTURES.glob(f"{number:02d}-*.json"))
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)


def normalize(payload):
    return normalize_fhir_claim(payload, SOURCE, strict_r4=True)


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_four_synthetic_fixtures(number):
    payload = fixture(number)
    before = deepcopy(payload)
    if number == 4:
        with pytest.raises(ValidationError):
            normalize(payload)
    else:
        result = normalize(payload)
        assert result.raw_source == before and payload == before
        assert result.allowed_amount is None and result.paid_amount is None
        assert not validate_claim_business_rules(result).errors
        NormalizedClaimResponse.model_validate(result.model_dump(exclude={"raw_source"}))
        if number == 2:
            assert result.created_at.isoformat() == "2026-11-01T23:30:00-05:00"
            assert len(result.diagnoses) == 2 and len(result.insurance) == 2
            assert len(result.lines[0].product_or_service.coding) == 2
            assert result.lines[0].modifier_concepts[0].selected.code == "25"
        if number == 3:
            assert result.lines[0].units is None and result.lines[0].source_net_amount is None
            assert result.lines[0].source_unit_price == Decimal("250.0")


@pytest.mark.parametrize("value,precision,day", [("2026", "year", None), ("2026-11", "month", None),
    ("2024-02-29", "day", date(2024, 2, 29)), ("2026-11-01T23:30:00-05:00", "timestamp", date(2026, 11, 1)),
    ("2026-11-01T00:00:00.123456789Z", "timestamp", date(2026, 11, 1))])
def test_created_precision_and_source_local_date(value, precision, day):
    payload = fixture(); payload["created"] = value
    result = normalize(payload)
    assert result.created_value == value and result.created_precision == precision
    assert result.claim_created_date == day
    assert result.date_of_service == date(2026, 10, 31)


@pytest.mark.parametrize("value", ["2023-02-29", "2026-11-01T12:00:00", "2026-11-01T12:00:60Z", "2026-11-01T12:00:00+14:30", "", "0000"])
def test_invalid_or_unsupported_created(value):
    payload = fixture(); payload["created"] = value
    with pytest.raises(ValidationError): normalize(payload)


@pytest.mark.parametrize("sequence", [True, False, "1", 1.0, 0, -1, 2147483648])
def test_strict_item_sequence(sequence):
    payload = fixture(); payload["item"][0]["sequence"] = sequence
    with pytest.raises(ValidationError): normalize(payload)


@pytest.mark.parametrize("change", ["both_diagnoses", "no_diagnosis", "dangling_diagnosis", "dangling_info", "duplicate_diagnosis", "both_service_dates"])
def test_choice_and_sequence_reference_failures(change):
    payload = fixture()
    if change == "both_diagnoses": payload["diagnosis"][0]["diagnosisReference"] = {"reference": "Condition/SYNTH-X"}
    if change == "no_diagnosis": payload["diagnosis"][0].pop("diagnosisCodeableConcept")
    if change == "dangling_diagnosis": payload["item"][0]["diagnosisSequence"] = [99]
    if change == "dangling_info": payload["item"][0]["informationSequence"] = [99]
    if change == "duplicate_diagnosis": payload["diagnosis"].append(deepcopy(payload["diagnosis"][0]))
    if change == "both_service_dates": payload["item"][0]["servicedPeriod"] = {"start": "2026-10-31"}
    with pytest.raises(ValidationError): normalize(payload)


def test_selection_preserves_all_values_and_is_order_independent():
    payload = fixture(2)
    first = normalize(payload)
    payload["identifier"].reverse(); payload["item"][0]["productOrService"]["coding"].reverse()
    second = normalize(payload)
    assert first.selected_business_identifier == second.selected_business_identifier
    assert first.lines[0].service_code == second.lines[0].service_code == "99213"
    assert len(second.identifiers) == 2


@pytest.mark.parametrize("kind", ["identifier", "coding"])
def test_equally_ranked_distinct_values_block_registration(kind):
    payload = fixture()
    if kind == "identifier":
        entry = deepcopy(payload["identifier"][0]); entry["value"] = "SYNTH-OTHER"
        payload["identifier"].append(entry)
    else:
        entry = deepcopy(payload["item"][0]["productOrService"]["coding"][0]); entry["code"] = "99214"
        payload["item"][0]["productOrService"]["coding"].append(entry)
    assert validate_claim_business_rules(normalize(payload)).errors


@pytest.mark.parametrize("change", ["status", "use", "focal", "required", "null", "grouped", "modifier_extension", "oversize_amount", "fractional_precision", "currency"])
def test_strict_profile_and_amount_gates(change):
    payload = fixture()
    if change == "status": payload["status"] = "cancelled"
    if change == "use": payload["use"] = "preauthorization"
    if change == "focal": payload["insurance"][0]["focal"] = False
    if change == "required": payload.pop("priority")
    if change == "null": payload["identifier"][0]["value"] = None
    if change == "grouped": payload["item"][0]["detail"] = [{"sequence": 1}]
    if change == "modifier_extension": payload["modifierExtension"] = [{"url": "https://example.invalid/unknown", "valueBoolean": True}]
    if change == "oversize_amount": payload["total"]["value"] = Decimal("10000000000000000")
    if change == "fractional_precision": payload["item"][0]["net"]["value"] = Decimal("1.001")
    if change == "currency": payload["item"][0]["net"]["currency"] = "EUR"
    assert validate_claim_business_rules(normalize(payload)).errors


def trusted_directory(claim):
    patient, provider, payer = uuid4(), uuid4(), uuid4()
    related = {}
    for insurance in claim.insurance:
        related[insurance.coverage.reference] = [RelatedResourceCandidate(entity_id=uuid4(),
            provider_organization_id=provider, patient_id=patient, payer_organization_id=payer,
            source_system=SOURCE, is_active=True, period_start=date(2026, 1, 1), period_end=date(2026, 12, 31))]
    for diagnosis in claim.diagnoses:
        if diagnosis.diagnosis_reference:
            related[diagnosis.diagnosis_reference.reference] = [RelatedResourceCandidate(entity_id=uuid4(),
                provider_organization_id=provider, patient_id=patient, source_system=SOURCE, is_active=True)]
    related["DocumentReference/SYNTH-DOCUMENT-001"] = [RelatedResourceCandidate(entity_id=uuid4(),
        provider_organization_id=provider, patient_id=patient, source_system=SOURCE, is_active=True)]
    return ReferenceDirectory(trusted_scope=True, source_system=SOURCE, provider_organization_id=provider,
        patients={"SYNTH-PATIENT-001": [ReferenceCandidate(entity_id=patient, is_active=True)]},
        organizations={"SYNTH-PROVIDER-001": [ReferenceCandidate(entity_id=provider, organization_type="PROVIDER", is_active=True)],
            "SYNTH-PAYER-001": [ReferenceCandidate(entity_id=payer, organization_type="PAYER", is_active=True)]}, related_resources=related)


@pytest.mark.parametrize("failure", [None, "missing", "ambiguous", "inactive", "patient", "provider", "payer", "source", "period"])
def test_coverage_condition_and_evidence_resolution(failure):
    claim = normalize(fixture(2)); directory = trusted_directory(claim)
    key = claim.insurance[0].coverage.reference
    record = directory.related_resources[key][0]
    if failure == "missing": directory.related_resources.pop(key)
    if failure == "ambiguous": directory.related_resources[key].append(record.model_copy())
    if failure == "inactive": record.is_active = False
    if failure == "patient": record.patient_id = uuid4()
    if failure == "provider": record.provider_organization_id = uuid4()
    if failure == "payer": record.payer_organization_id = uuid4()
    if failure == "source": record.source_system = "DIFFERENT"
    if failure == "period": record.period_end = date(2026, 1, 1)
    result = validate_claim_references(claim, directory)
    assert result.is_valid == (failure is None)


@pytest.mark.parametrize("change,expected", [("same", "RESOURCE_REPLAY"), ("content", "RESOURCE_CONFLICT"), ("version", "RESOURCE_REVISION"), ("business", "BUSINESS_IDENTIFIER")])
def test_resource_replay_conflict_revision_and_business_duplicates(change, expected):
    old = normalize(fixture()); payload = fixture()
    if change == "content": payload["status"] = "draft"
    if change == "version": payload["meta"]["versionId"] = "opaque-vB"
    if change == "business": payload["id"] = "SYNTH-NEW-ID"
    result = detect_duplicate_candidates(normalize(payload), [old])
    assert result.is_duplicate and result.candidates[0].match_type == expected


def test_source_json_and_bytes_are_independent_of_pydantic_serialization():
    body = b'{"source_system":"SYNTHETIC_HOSPITAL_EHR","claim":{"resourceType":"Claim","id":"SYNTH-P","created":"2026-11-01T23:30:00-05:00","item":[{"sequence":1,"net":{"value":0.123456789123456789,"currency":"USD"}}],"custom":null}}'
    envelope = policy.parse_original_request(body)
    model = ClaimIntakeRequest.model_validate(envelope)
    assert envelope["claim"] != model.claim.model_dump(by_alias=True, mode="json")
    assert envelope["claim"]["item"][0]["net"]["value"] == Decimal("0.123456789123456789")
    proof = {"original_request": body.decode(), "original_request_sha256": hashlib.sha256(body).hexdigest(),
             "source_payload_sha256": policy.source_digest(envelope["claim"])}
    intake = ClaimIntake(source_system=SOURCE, validation_result={"_a01_source": proof}, raw_source={})
    assert service._original_source(intake) == envelope["claim"]
    intake.target_dispute_id = uuid4()
    assert intake.raw_source == {} and service._original_source(intake) == envelope["claim"]
    proof["original_request"] += " "
    with pytest.raises(service.RegistrationConflict): service._original_source(intake)


@pytest.mark.parametrize("body", [b'{"claim":{},"claim":{}}', b'{"claim":{"x":NaN}}'])
def test_duplicate_json_keys_and_nonfinite_tokens_rejected(body):
    with pytest.raises(ValueError): policy.parse_original_request(body)


def test_import_endpoint_captures_original_body_and_does_not_create_dispute(monkeypatch):
    from backend.app.main import app
    from backend.app.core.database import get_db
    from backend.app.core.human_auth import get_current_principal
    from backend.app.modules.provider_preidr.api import canonical_claims as api
    from backend.app.modules.provider_preidr.services.A01_claim_intake import a01_deployment
    original = dict(app.dependency_overrides)
    db = MagicMock(); captured = {}
    app.dependency_overrides[get_db] = lambda: db
    user, provider = uuid4(), uuid4()
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(user_id=user, permissions={"claim:import"})
    monkeypatch.setitem(policy.AUTHORIZED_IMPORT_SOURCES, str(user), frozenset({SOURCE}))
    monkeypatch.setattr(a01_deployment, "configured_sources", lambda: {SOURCE: provider})
    monkeypatch.setattr(api, "authorize", lambda *args: None)
    monkeypatch.setattr(api, "require_storage", lambda *args: None)
    def import_claim(db, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(intake_id=uuid4(), intake_status="PENDING_REVIEW")
    monkeypatch.setattr(service, "import_external_claim", import_claim)
    body = ('{"source_system":"' + SOURCE + '","claim":' + policy.lossless_json(fixture(2)) + '}').encode()
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/v1/provider-preidr/organizations/{provider}/claim-imports", content=body, headers={"Content-Type": "application/json"})
        assert response.status_code == 201
        assert captured["original_body"] == body
        assert captured["payload"] == policy.parse_original_request(body)["claim"]
        assert "auto_register" not in captured
        db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear(); app.dependency_overrides.update(original)


def test_real_a01_import_to_registration_with_mocked_storage_and_trusted_references(monkeypatch):
    payload = fixture(2)
    body = policy.lossless_json({"source_system": SOURCE, "claim": payload}).encode()
    directory = trusted_directory(normalize(payload))
    provider = directory.organizations["SYNTH-PROVIDER-001"][0].entity_id
    monkeypatch.setattr(service, "build_reference_directory", lambda *args: directory)
    db = MagicMock(); added = []
    db.scalars.return_value.all.return_value = []
    def add(row):
        if isinstance(row, ClaimIntake): row.intake_id = uuid4()
        added.append(row)
    db.add.side_effect = add
    intake = service.import_external_claim(db, provider_id=provider, user_id=uuid4(),
        source_system=SOURCE, payload=payload, original_body=body)
    assert intake.intake_status == "APPROVED"
    assert intake.target_dispute_id is None and intake.linked_dispute_id is None
    assert intake.validation_result["_a01_source"]["original_request"].encode() == body
    assert service._original_source(intake) == payload
    # Clean claim is automatically registered as CanonicalClaim in the same transaction
    canonical_candidates = [row for row in added if isinstance(row, CanonicalClaim)]
    assert len(canonical_candidates) == 1
    canonical = canonical_candidates[0]
    assert canonical.source_claim_id == payload["id"]
    assert canonical.source_payload_sha256 == policy.source_digest(payload)
    assert canonical.normalized_claim["provenance"]["original_request_sha256"] == hashlib.sha256(body).hexdigest()
    assert canonical.normalized_claim["allowed_amount"] is None and canonical.normalized_claim["paid_amount"] is None
    db.scalars.return_value.all.return_value = [intake]
    assert service.import_external_claim(db, provider_id=provider, user_id=uuid4(),
        source_system=SOURCE, payload=payload, original_body=body) is intake
    assert len([row for row in added if isinstance(row, CanonicalClaim)]) == 1
    assert canonical.source_claim_id == payload["id"]
    assert canonical.source_payload_sha256 == policy.source_digest(payload)
    assert canonical.normalized_claim["provenance"]["original_request_sha256"] == hashlib.sha256(body).hexdigest()
    assert canonical.normalized_claim["allowed_amount"] is None and canonical.normalized_claim["paid_amount"] is None
    assert len(canonical.normalized_claim["diagnoses"]) == 2
    assert canonical.normalized_claim["lines"][0]["modifier_concepts"][0]["selected"]["code"] == "25"
    assert all(row.__table__.name not in {"dispute_case", "dispute_claim", "dispute_line_item"} for row in added)


def test_unconfigured_related_reference_adapter_fails_closed():
    claim = normalize(fixture())
    directory = trusted_directory(claim); directory.related_resources.clear()
    assert not validate_claim_references(claim, directory).is_valid


def test_business_identifier_without_configured_namespace_stays_unselected(monkeypatch):
    monkeypatch.delitem(policy.CONNECTOR_POLICIES, SOURCE)
    result = normalize(fixture())
    assert result.selected_business_identifier is None
    assert result.identifier_selection_status == "UNSELECTED"
    assert len(result.identifiers) == 1


@pytest.mark.parametrize("value,valid", [(Decimal("9999999999999999.99"), True), (Decimal("10000000000000000"), False), (Decimal("0"), True), (Decimal("-0.01"), False), (Decimal("0.001"), False)])
def test_money_boundaries_without_rounding(value, valid):
    payload = fixture(); payload["item"][0]["net"]["value"] = value
    assert (not validate_claim_business_rules(normalize(payload)).errors) == valid


@pytest.mark.parametrize("identifier,valid", [("x" * 64, True), ("x" * 65, False), ("bad_id", False)])
def test_strict_resource_id_boundary(identifier, valid):
    payload = fixture(); payload["id"] = identifier
    assert (not validate_claim_business_rules(normalize(payload)).errors) == valid


def test_adjudication_extras_are_preserved_but_never_normalized():
    payload = fixture()
    payload.update({"allowed_amount": 999, "paid_amount": 998, "adjudication": [{"amount": {"value": 997}}]})
    result = normalize(payload)
    assert result.raw_source == payload
    assert result.allowed_amount is None and result.paid_amount is None


def test_normalization_does_not_alias_mutable_original_source():
    payload = fixture(); original = deepcopy(payload)
    result = normalize(payload)
    payload["item"][0]["productOrService"]["coding"][0]["code"] = "CHANGED"
    assert result.raw_source == original


def test_private_source_evidence_not_exposed_as_validation_diagnostics():
    from backend.app.modules.provider_preidr.schemas.api import ClaimIntakeDetailResponse
    assert ClaimIntakeDetailResponse.public_validation_only({"business_validation": {}, "_a01_source": {"original_request": "protected"}}) == {"business_validation": {}}


def test_unbound_import_namespace_is_denied():
    assert not policy.source_is_authorized(uuid4(), SOURCE)
