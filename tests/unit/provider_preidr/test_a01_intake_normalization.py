from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4
import pytest

from backend.app.modules.provider_preidr.agents.a01_claim_intake.business_validator import (
    validate_claim_business_rules,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.claim_normalizer import (
    normalize_fhir_claim,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_directory import (
    build_saved_intake_reference_directory,
)
from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import validate_claim_references
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.consistency_checker import (
    check_claim_consistency,
)
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.financial_calculator import (
    calculate_claim_financials,
)
from backend.app.modules.provider_preidr.schemas.analysis import (
    ClaimFinancialInput,
    LineFinancialInput,
)
from backend.app.modules.provider_preidr.schemas.validation import ReferenceCandidate, ReferenceDirectory
from backend.app.modules.provider_preidr.services.A01_claim_intake import canonical_claim_service


def _base_fhir_claim(
    *,
    total: dict | None = None,
    line_net: dict | None = None,
    location: dict | None = None,
    extra_item_fields: dict | None = None,
) -> dict:
    item: dict = {
        "sequence": 1,
        "productOrService": {
            "coding": [{"system": "http://www.ama-assn.org/go/cpt", "code": "99213"}]
        },
        "servicedDate": "2026-11-01",
    }
    if line_net is not None:
        item["net"] = line_net
    if location is not None:
        item["locationCodeableConcept"] = location
    if extra_item_fields:
        item.update(extra_item_fields)

    payload: dict = {
        "resourceType": "Claim",
        "id": "CLM-TEST-NORM-001",
        "status": "active",
        "type": {"coding": [{"code": "professional"}]},
        "created": "2026-11-09",
        "item": [item],
    }
    if total is not None:
        payload["total"] = total
    return payload


def _to_fin_input(norm) -> ClaimFinancialInput:
    return ClaimFinancialInput(
        claim_id=norm.source_claim_id,
        billed_amount=norm.billed_amount,
        allowed_amount=norm.allowed_amount,
        paid_amount=norm.paid_amount,
        currency=norm.currency,
        lines=[
            LineFinancialInput(
                line_number=line.line_number,
                billed_amount=line.source_net_amount,
                currency=line.currency,
                service_code=line.service_code,
                service_date=line.service_date,
                units=line.units,
            )
            for line in norm.lines
        ],
    )


@pytest.mark.parametrize(
    ("scenario", "expected_status"),
    [("valid", "PENDING_REVIEW"), ("invalid", "VALIDATION_FAILED"),
     ("missing_reference", "REFERENCE_FAILED"), ("duplicate", "DUPLICATE_REVIEW")],
)
def test_a01_staged_validation_preview(monkeypatch, scenario, expected_status):
    provider_id = uuid4()
    intake_id = uuid4()
    payload = _base_fhir_claim(
        total={"value": 145, "currency": "USD"},
    )
    source_system = "METRO_HOSPITAL_BILLING"
    payload.update({
        "sourceMetadata": {"sourceSystem": source_system, "recordGeneration": "generated_test_dataset"},
        "type": "PROFESSIONAL",
        "patient": {"reference": "Patient/patient-one"},
        "provider": {"reference": "Organization/provider-one"},
        "insurer": {"reference": "Organization/payer-one"},
        "item": [
            {"sequence": 1, "serviceCode": "99213", "serviceCodeSystem": "http://www.ama-assn.org/go/cpt",
             "serviceDate": "2026-11-01", "quantity": 2, "unitPrice": 50, "netAmount": 100, "currency": "USD"},
            {"sequence": 2, "serviceCode": "99214", "serviceCodeSystem": "http://www.ama-assn.org/go/cpt",
             "serviceDate": "2026-11-01", "quantity": {"value": 1, "unit": "minute", "system": "http://unitsofmeasure.org", "code": "min"},
             "unitPrice": 45, "netAmount": 45, "currency": "USD"},
        ],
    })
    directory = ReferenceDirectory(
        patients={"patient-one": [ReferenceCandidate(entity_id=uuid4(), is_active=True)]},
        organizations={
            "provider-one": [ReferenceCandidate(entity_id=provider_id, organization_type="PROVIDER", is_active=True)],
            "payer-one": [ReferenceCandidate(entity_id=uuid4(), organization_type="PAYER", is_active=True)],
        },
    )
    monkeypatch.setattr(canonical_claim_service, "build_saved_intake_reference_directory", lambda *_: directory)
    if scenario == "invalid":
        del payload["id"]
        payload["item"][0]["quantity"] = "invalid"
    if scenario == "missing_reference":
        del payload["insurer"]
    original = deepcopy(payload)
    receipt = SimpleNamespace(
        intake_id=intake_id, intake_status="RECEIVED", source_system=source_system,
        raw_source=payload, validation_result=None,
    )
    duplicate = SimpleNamespace(
        intake_id=uuid4(), intake_status="RECEIVED", source_system=source_system,
        raw_source=payload, validation_result=None,
    )
    db = Mock()
    db.scalar.return_value = receipt
    db.scalars.return_value.all.return_value = [duplicate] if scenario == "duplicate" else []
    result = canonical_claim_service.preview_intake_validation(db, intake_id=intake_id, provider_id=provider_id)

    assert result["intake_status"] == receipt.intake_status == "RECEIVED"
    assert receipt.raw_source == original
    assert result["validation_status"] == expected_status
    if scenario == "invalid":
        assert {issue.code for issue in result["business_validation"].errors} == {
            "MISSING_REQUIRED_FIELD", "INVALID_SOURCE_FORMAT",
        }
        db.scalars.assert_not_called()
    else:
        assert result["business_validation"].is_valid
        assert result["reference_validation"].is_valid is (scenario != "missing_reference")
        normalized = result["normalized_claim"]
        assert normalized.source_claim_id == payload["id"]
        assert normalized.claim_type == "professional"
        assert normalized.type_concept.coding[0].system == "http://terminology.hl7.org/CodeSystem/claim-type"
        assert [(line.service_code, line.units, line.source_unit_price, line.source_net_amount,
                 line.currency, line.unit_price_currency) for line in normalized.lines] == [
            ("99213", Decimal(2), Decimal(50), Decimal(100), "USD", "USD"),
            ("99214", Decimal(1), Decimal(45), Decimal(45), "USD", "USD"),
        ]
        assert normalized.lines[1].quantity_details == original["item"][1]["quantity"]
        assert normalized.allowed_amount is None and normalized.paid_amount is None
        assert result["duplicate_detection"].is_duplicate is (scenario == "duplicate")
        assert intake_id in db.scalars.call_args.args[0].compile().params.values()
    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.flush.assert_not_called()
    receipt.linked_dispute_claim_id = None
    db.scalar.side_effect = [receipt, None]
    canonical_id = uuid4()
    with monkeypatch.context() as persistence:
        def canonicalize(db, *, intake, **_):
            intake.intake_status = "APPROVED"
            return SimpleNamespace(canonical_claim_id=canonical_id)
        persistence.setattr(canonical_claim_service, "_persist_registration", canonicalize)
        saved = canonical_claim_service.validate_and_save_intake(db, intake_id=intake_id, provider_id=provider_id, user_id=uuid4())
    expected_intake_status = "APPROVED" if scenario == "valid" else expected_status
    assert saved["intake_status"] == receipt.intake_status == expected_intake_status
    assert saved["review"]["is_exception"] is (scenario != "valid")
    assert saved.get("canonical_claim_id") == (canonical_id if scenario == "valid" else None)
    assert receipt.validation_result["_a01_workflow"]["validation_history"][-1]["status"] == expected_intake_status
    assert receipt.raw_source == original
    db.commit.assert_called_once()


def test_a01_saved_metro_mapping_does_not_relax_fhir_submissions():
    from pydantic import ValidationError

    source = _base_fhir_claim(extra_item_fields={"quantity": 1, "unitPrice": 50})
    source["type"] = "INSTITUTIONAL"
    with pytest.raises(ValidationError):
        canonical_claim_service._normalize_saved_intake(source, "METRO_HOSPITAL_BILLING")
    source["sourceMetadata"] = {"sourceSystem": "METRO_HOSPITAL_BILLING", "recordGeneration": "generated_test_dataset"}
    with pytest.raises(ValidationError):
        canonical_claim_service._normalize_saved_intake(source, "METRO_HOSPITAL_BILLING", strict_r4=True)
    with pytest.raises(ValidationError):
        normalize_fhir_claim(source, "METRO_HOSPITAL_BILLING")
    assert canonical_claim_service._normalize_saved_intake(source, "METRO_HOSPITAL_BILLING").claim_type == "institutional"


@pytest.mark.parametrize(
    ("case", "expected_code"),
    [
        ("linked", None),
        ("unknown_patient", "PATIENT_NOT_FOUND"),
        ("unknown_payer", "ORGANIZATION_NOT_FOUND"),
        ("unlinked_provider", "ORGANIZATION_NOT_FOUND"),
        ("provider_reused_as_payer", "ORGANIZATION_TYPE_MISMATCH"),
        ("ambiguous_payer", "AMBIGUOUS_ORGANIZATION"),
    ],
)
def test_saved_intake_uuid_reference_resolution(case, expected_code):
    patient_id, provider_id, payer_id = uuid4(), uuid4(), uuid4()
    intake = SimpleNamespace(
        patient_id=patient_id, provider_organization_id=provider_id, payer_organization_id=payer_id,
    )
    raw = _base_fhir_claim()
    raw.update({
        "patient": {"reference": f"Patient/{patient_id}"},
        "provider": {"reference": f"Organization/{provider_id}"},
        "insurer": {"reference": f"Organization/{payer_id}"},
    })
    if case == "unlinked_provider":
        raw["provider"]["reference"] = f"Organization/{uuid4()}"
    if case == "provider_reused_as_payer":
        raw["insurer"]["reference"] = raw["provider"]["reference"]
        intake.payer_organization_id = provider_id
    claim = normalize_fhir_claim(raw, "METRO_HOSPITAL_BILLING")
    db = Mock()

    def query(statement, params):
        result = Mock()
        if "patient_id" in params:
            assert "WHERE patient_id = :patient_id" in str(statement)
            assert params == {"patient_id": patient_id, "provider_id": provider_id}
            rows = [] if case == "unknown_patient" else [{"patient_id": patient_id, "is_active": True}]
        else:
            assert "WHERE organization_id = :organization_id" in str(statement)
            identity = params["organization_id"]
            assert identity in {provider_id, payer_id}
            rows = [{
                "organization_id": identity, "is_active": True,
                "organization_type": "PROVIDER" if identity == provider_id else "PAYER",
            }]
            if identity == payer_id and case == "unknown_payer":
                rows = []
            if identity == payer_id and case == "ambiguous_payer":
                rows.append({**rows[0], "organization_id": uuid4()})
        result.mappings.return_value.all.return_value = rows
        return result

    db.execute.side_effect = query
    directory = build_saved_intake_reference_directory(db, claim, intake)
    resolved = validate_claim_references(claim, directory)
    if expected_code is None:
        assert resolved.is_valid
        assert (resolved.patient_id, resolved.provider_organization_id, resolved.payer_organization_id) == (
            patient_id, provider_id, payer_id,
        )
    else:
        assert not resolved.is_valid
        assert [issue.code for issue in resolved.errors] == [expected_code]
    if case == "provider_reused_as_payer":
        assert db.execute.call_count == 2
    assert claim.raw_source == raw


def test_a01_total_and_line_match_preserves_currency():
    payload = _base_fhir_claim(
        total={"value": 250.0, "currency": "eur"},
        line_net={"value": 250.0, "currency": "EUR"},
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount == Decimal("250.0")
    assert norm.currency == "EUR"
    assert norm.lines[0].source_net_amount == Decimal("250.0")
    assert norm.lines[0].currency == "EUR"
    assert norm.claim_type == "professional"
    assert str(norm.date_of_service) == "2026-11-01"

    fin = calculate_claim_financials(_to_fin_input(norm))
    cons = check_claim_consistency(_to_fin_input(norm))
    assert fin.total_billed_header == Decimal("250.00")
    assert fin.billed_amount_effective == Decimal("250.00")
    assert fin.billed_amount_source == "HEADER"
    assert fin.currency == "EUR"
    assert cons.billed_consistency.status == "PERFECT_MATCH"


def test_a01_total_and_line_mismatch_preserves_both_and_reports_discrepancy():
    payload = _base_fhir_claim(
        total={"value": 300.0, "currency": "USD"},
        line_net={"value": 250.0, "currency": "USD"},
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount == Decimal("300.0")
    assert norm.lines[0].source_net_amount == Decimal("250.0")

    fin = calculate_claim_financials(_to_fin_input(norm))
    cons = check_claim_consistency(_to_fin_input(norm))
    assert fin.total_billed_header == Decimal("300.00")
    assert fin.total_billed_lines == Decimal("250.00")
    assert fin.billed_amount_effective == Decimal("300.00")
    assert fin.billed_amount_source == "HEADER"
    assert cons.billed_consistency.status == "MATERIAL_DISCREPANCY"
    assert cons.billed_consistency.delta == Decimal("50.00")


def test_a01_missing_total_with_line_amount_derives_without_header():
    payload = _base_fhir_claim(
        total=None,
        line_net={"value": 250.0, "currency": "USD"},
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount is None
    assert norm.currency is None
    assert norm.lines[0].source_net_amount == Decimal("250.0")

    fin = calculate_claim_financials(_to_fin_input(norm))
    assert fin.total_billed_header is None
    assert fin.billed_amount_effective == Decimal("250.00")
    assert fin.billed_amount_source == "DERIVED_FROM_LINES"


def test_a01_total_present_with_missing_line_amount_preserves_header():
    payload = _base_fhir_claim(
        total={"value": 250.0, "currency": "USD"},
        line_net=None,
    )
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount == Decimal("250.0")
    assert norm.lines[0].source_net_amount is None

    fin = calculate_claim_financials(_to_fin_input(norm))
    assert fin.total_billed_header == Decimal("250.00")
    assert fin.billed_amount_effective == Decimal("250.00")
    assert fin.billed_amount_source == "HEADER"


def test_a01_both_header_and_line_missing_keeps_billed_unavailable():
    payload = _base_fhir_claim(total=None, line_net=None)
    norm = normalize_fhir_claim(payload, "TEST_PORTAL")
    assert norm.billed_amount is None
    assert norm.lines[0].source_net_amount is None

    fin = calculate_claim_financials(_to_fin_input(norm))
    assert fin.billed_amount_effective is None
    assert fin.billed_amount_source == "UNAVAILABLE"


def test_a01_missing_or_invalid_currency_never_invents_usd():
    missing_curr = _base_fhir_claim(total={"value": 250.0}, line_net={"value": 250.0})
    norm_missing = normalize_fhir_claim(missing_curr, "TEST_PORTAL")
    assert norm_missing.currency is None
    assert norm_missing.lines[0].currency is None
    val_missing = validate_claim_business_rules(norm_missing)
    assert any(w.code == "MISSING_HEADER_CURRENCY" for w in val_missing.warnings)
    assert any(w.code == "MISSING_CURRENCY" for w in val_missing.warnings)

    bad_curr = _base_fhir_claim(
        total={"value": 250.0, "currency": "DOLLARS"},
        line_net={"value": 250.0, "currency": "US"},
    )
    norm_bad = normalize_fhir_claim(bad_curr, "TEST_PORTAL")
    val_bad = validate_claim_business_rules(norm_bad)
    assert val_bad.is_valid is False
    assert sum(1 for e in val_bad.errors if e.code == "INVALID_CURRENCY_FORMAT") == 2


def test_a01_pos_normalization_unsupported_and_conflict():
    # Valid recognized single digit zero-padded -> "02"
    pos_valid = normalize_fhir_claim(
        _base_fhir_claim(location={"coding": [{"code": "2"}]}),
        "TEST_PORTAL",
    )
    assert pos_valid.lines[0].place_of_service == "02"
    assert pos_valid.lines[0].place_of_service_raw == "2"
    assert pos_valid.lines[0].place_of_service_status == "VALID"

    # Unsupported code
    pos_bad = normalize_fhir_claim(
        _base_fhir_claim(location={"coding": [{"code": "XYZ"}]}),
        "TEST_PORTAL",
    )
    assert pos_bad.lines[0].place_of_service is None
    assert pos_bad.lines[0].place_of_service_raw == "XYZ"
    assert pos_bad.lines[0].place_of_service_status == "UNSUPPORTED"
    val_bad = validate_claim_business_rules(pos_bad)
    assert any(w.code == "UNSUPPORTED_PLACE_OF_SERVICE" for w in val_bad.warnings)

    # Conflicting codes on same item
    pos_conflict = normalize_fhir_claim(
        _base_fhir_claim(
            location={"coding": [{"code": "11"}, {"code": "23"}]},
        ),
        "TEST_PORTAL",
    )
    assert pos_conflict.lines[0].place_of_service is None
    assert pos_conflict.lines[0].place_of_service_status == "CONFLICT"
    assert "11" in pos_conflict.lines[0].place_of_service_raw
    assert "23" in pos_conflict.lines[0].place_of_service_raw
    val_conflict = validate_claim_business_rules(pos_conflict)
    assert any(w.code == "CONFLICTING_PLACE_OF_SERVICE" for w in val_conflict.warnings)

    # Unknown extra FHIR fields preserved cleanly
    extra_norm = normalize_fhir_claim(
        _base_fhir_claim(extra_item_fields={"unknownCustomTag": "preserve-me"}),
        "TEST_PORTAL",
    )
    assert extra_norm.raw_source["item"][0]["unknownCustomTag"] == "preserve-me"



def test_a01_reference_validation_distinguishes_missing_not_found_inactive_ambiguous_resolved():
    from uuid import uuid4
    from backend.app.modules.provider_preidr.agents.a01_claim_intake.reference_validator import (
        validate_claim_references,
    )
    from backend.app.modules.provider_preidr.models.claim_intake import ClaimIntake
    from backend.app.modules.provider_preidr.schemas.validation import (
        ReferenceCandidate,
        ReferenceDirectory,
    )

    valid_dir = ReferenceDirectory(
        patients={
            "PAT-OK": [ReferenceCandidate(entity_id=uuid4(), is_active=True)],
            "PAT-INACT": [ReferenceCandidate(entity_id=uuid4(), is_active=False)],
            "PAT-DUP": [
                ReferenceCandidate(entity_id=uuid4(), is_active=True),
                ReferenceCandidate(entity_id=uuid4(), is_active=True),
            ],
        },
        organizations={
            "PRV-OK": [ReferenceCandidate(entity_id=uuid4(), organization_type="PROVIDER", is_active=True)],
            "PAY-OK": [ReferenceCandidate(entity_id=uuid4(), organization_type="PAYER", is_active=True)],
        },
    )

    # 1. Missing all references
    missing_payload = _base_fhir_claim()
    missing_norm = normalize_fhir_claim(missing_payload, "PORTAL")
    res_missing = validate_claim_references(missing_norm, valid_dir)
    assert res_missing.is_valid is False
    assert res_missing.reference_status == "MISSING_REQUIRED_REFERENCES"
    assert res_missing.patient_status == "MISSING"
    assert res_missing.provider_status == "MISSING"
    assert res_missing.payer_status == "MISSING"

    # Verify ClaimIntake ORM property computes the same granular status cleanly
    orm_missing = ClaimIntake(
        source_system="Provider Portal",
        source_claim_id="TEST-REF-PROP",
        intake_status="REFERENCE_FAILED",
        raw_source=missing_payload,
        validation_result={"reference_validation": res_missing.model_dump(mode="json")},
    )
    assert orm_missing.reference_status == "MISSING_REQUIRED_REFERENCES"
    assert orm_missing.reference_summary["patient_status"] == "MISSING"

    # 2. Not found
    nf_payload = _base_fhir_claim()
    nf_payload.update({
        "patient": {"reference": "Patient/PAT-404"},
        "provider": {"reference": "Organization/PRV-OK"},
        "insurer": {"reference": "Organization/PAY-OK"},
    })
    res_nf = validate_claim_references(normalize_fhir_claim(nf_payload, "PORTAL"), valid_dir)
    assert res_nf.reference_status == "REFERENCE_NOT_FOUND"
    assert res_nf.patient_status == "NOT_FOUND"
    assert res_nf.provider_status == "RESOLVED"
    assert res_nf.payer_status == "RESOLVED"

    # 3. Inactive
    inact_payload = dict(nf_payload, patient={"reference": "Patient/PAT-INACT"})
    res_inact = validate_claim_references(normalize_fhir_claim(inact_payload, "PORTAL"), valid_dir)
    assert res_inact.reference_status == "REFERENCE_INACTIVE"
    assert res_inact.patient_status == "INACTIVE"

    # 4. Ambiguous
    amb_payload = dict(nf_payload, patient={"reference": "Patient/PAT-DUP"})
    res_amb = validate_claim_references(normalize_fhir_claim(amb_payload, "PORTAL"), valid_dir)
    assert res_amb.reference_status == "REFERENCE_AMBIGUOUS"
    assert res_amb.patient_status == "AMBIGUOUS"

    # 5. Resolved
    ok_payload = dict(nf_payload, patient={"reference": "Patient/PAT-OK"})
    res_ok = validate_claim_references(normalize_fhir_claim(ok_payload, "PORTAL"), valid_dir)
    assert res_ok.is_valid is True
    assert res_ok.reference_status == "RESOLVED"
    assert res_ok.patient_status == "RESOLVED"
